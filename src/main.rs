mod config;
mod daemon;
mod locate;
mod scheduler;
mod service;
mod setter;
mod solar;
mod theme;

use anyhow::{Context, Result, bail};
use chrono::{Local, NaiveDate};
use clap::{Parser, Subcommand};
use config::Config;
use serde::Serialize;
use setter::ApplyTargets;
use std::env;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

#[derive(Parser)]
#[command(
    name = "ddw",
    version,
    about = "Dynamic Desktop Wallpaper (.ddw) CLI & daemon for Arch Linux and KDE Plasma 6"
)]
struct Cli {
    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    /// Set active .ddw theme, save config, apply immediately, and notify running daemon
    Set {
        /// Path to a .ddw archive or unpacked theme directory
        path: PathBuf,
        /// Only update config & cache without applying wallpaper immediately
        #[arg(long)]
        no_apply: bool,
    },
    /// Compute current wallpaper slice and apply it once
    Apply {
        /// Only apply to KDE desktop wallpaper
        #[arg(long, conflicts_with_all = ["lock_only", "login_only"])]
        desktop_only: bool,
        /// Only sync KDE lock screen (kscreenlockerrc)
        #[arg(long, conflicts_with_all = ["desktop_only", "login_only"])]
        lock_only: bool,
        /// Only update login screen image (/var/lib/ddw/login.jpg)
        #[arg(long, conflicts_with_all = ["desktop_only", "lock_only"])]
        login_only: bool,
    },
    /// Run background event-driven daemon (timerfd + signalfd)
    Daemon,
    /// Notify a running daemon (SIGHUP) to reload config and immediately re-apply
    Reload,
    /// Pause automatic switching (daemon keeps running, `ddw apply` still works)
    Pause,
    /// Resume automatic switching after `ddw pause`
    Resume,
    /// Show theme metadata, solar times, and 24-hour wallpaper transition schedule
    Info {
        /// Optional .ddw theme path (defaults to configured theme_path)
        path: Option<PathBuf>,
        /// Target date in YYYY-MM-DD format (defaults to today)
        #[arg(long)]
        date: Option<String>,
        /// Output structured JSON (used by ddw-gui and scripts)
        #[arg(long)]
        json: bool,
    },
    /// Lookup approximate geographic coordinates once via IP geolocation
    Locate {
        /// Save discovered latitude & longitude into ~/.config/ddw/config.toml
        #[arg(long)]
        save: bool,
        /// Output structured JSON
        #[arg(long)]
        json: bool,
    },
    /// Manage systemd --user service and login screen setup script
    Service {
        #[command(subcommand)]
        action: ServiceAction,
    },
    /// Clear extracted .ddw theme cache (~/.cache/ddw/themes)
    ClearCache,
    /// Launch the WinDynamicDesktop-style PyQt6 GUI (ddw-gui)
    Gui,
}

#[derive(Subcommand)]
enum ServiceAction {
    /// Install ~/.config/systemd/user/ddw.service
    Install {
        /// Also enable and start the service immediately
        #[arg(long)]
        enable: bool,
    },
    /// Disable and remove ~/.config/systemd/user/ddw.service
    Uninstall,
    /// Print the one-time setup script for Plasma Login Manager (/etc/plasmalogin.conf)
    PrintLoginSetup,
}

#[derive(Serialize)]
struct InfoPayload {
    theme_name: String,
    display_name: String,
    source_path: PathBuf,
    image_dir: PathBuf,
    image_credits: Option<String>,
    four_segments: bool,
    day_highlight_path: PathBuf,
    night_highlight_path: PathBuf,
    mode: config::ScheduleMode,
    paused: bool,
    latitude: f64,
    longitude: f64,
    login_sync_initialized: bool,
    solar: solar::SolarData,
    current: scheduler::ScheduleDecision,
    timeline: Vec<scheduler::TimelineEntry>,
}

fn main() -> Result<()> {
    let cli = Cli::parse();

    match cli.command {
        Commands::Set { path, no_apply } => cmd_set(path, no_apply),
        Commands::Apply {
            desktop_only,
            lock_only,
            login_only,
        } => cmd_apply(desktop_only, lock_only, login_only),
        Commands::Daemon => daemon::run_daemon(),
        Commands::Reload => {
            if daemon::notify_reload() {
                println!("Sent reload signal (SIGHUP) to running ddw daemon.");
            } else {
                println!("No running ddw daemon found.");
            }
            Ok(())
        }
        Commands::Pause => cmd_set_paused(true),
        Commands::Resume => cmd_set_paused(false),
        Commands::Info { path, date, json } => cmd_info(path, date, json),
        Commands::Locate { save, json } => cmd_locate(save, json),
        Commands::Service { action } => cmd_service(action),
        Commands::ClearCache => {
            let count = theme::clear_cache()?;
            println!("Cleared {count} cached theme entries.");
            Ok(())
        }
        Commands::Gui => cmd_gui(),
    }
}

fn cmd_set(path: PathBuf, no_apply: bool) -> Result<()> {
    let loaded = theme::load_theme(&path)?;
    let mut cfg = Config::load()?;
    cfg.theme_path = Some(loaded.source_path.clone());
    let cfg_path = cfg.save()?;
    println!(
        "Saved theme '{}' ({}) to {}",
        loaded.name,
        loaded.source_path.display(),
        cfg_path.display()
    );

    if !no_apply {
        let now = Local::now();
        let decision = scheduler::evaluate(&loaded, &cfg, now)?;
        let targets = ApplyTargets::all_enabled(&cfg.wallpaper);
        let report = setter::apply_wallpaper(&decision.image_path, &cfg.wallpaper, targets, false)?;
        println!(
            "Applied [{}] {} (next switch: {})",
            decision.segment.label_zh(),
            decision.image_filename,
            decision.next_update.format("%Y-%m-%d %H:%M:%S")
        );
        for w in report.warnings {
            eprintln!("Warning: {w}");
        }
    }

    if daemon::notify_reload() {
        println!("Notified running ddw daemon to reload.");
    }

    Ok(())
}

fn cmd_set_paused(paused: bool) -> Result<()> {
    let mut cfg = Config::load()?;
    if cfg.paused == paused {
        println!(
            "Automatic switching is already {}.",
            if paused { "paused" } else { "running" }
        );
        return Ok(());
    }
    cfg.paused = paused;
    let path = cfg.save()?;
    println!(
        "Automatic switching {} (saved to {}).",
        if paused { "paused" } else { "resumed" },
        path.display()
    );
    if daemon::notify_reload() {
        println!("Notified running ddw daemon.");
    } else {
        println!("No running ddw daemon; the setting applies on next start.");
    }
    Ok(())
}

fn cmd_apply(desktop_only: bool, lock_only: bool, login_only: bool) -> Result<()> {
    let cfg = Config::load()?;
    let theme_path = cfg
        .theme_path
        .as_ref()
        .context("no theme_path configured; run `ddw set <path.ddw>` first")?;
    let loaded = theme::load_theme(theme_path)?;
    let now = Local::now();
    let decision = scheduler::evaluate(&loaded, &cfg, now)?;

    let targets = if desktop_only {
        ApplyTargets::desktop_only()
    } else if lock_only {
        ApplyTargets::lock_only()
    } else if login_only {
        ApplyTargets::login_only()
    } else {
        ApplyTargets::all_enabled(&cfg.wallpaper)
    };

    let report = setter::apply_wallpaper(&decision.image_path, &cfg.wallpaper, targets, false)?;
    println!(
        "Applied [{}] {} (desktop={}, lock={}, login={})",
        decision.segment.label_zh(),
        decision.image_filename,
        report.desktop_applied,
        report.lock_applied,
        report.login_applied
    );
    for w in report.warnings {
        eprintln!("Warning: {w}");
    }
    Ok(())
}

fn cmd_info(path: Option<PathBuf>, date: Option<String>, json: bool) -> Result<()> {
    let cfg = Config::load()?;
    let resolved_path = match path.or_else(|| cfg.theme_path.clone()) {
        Some(p) => p,
        None => bail!("no theme specified and no theme_path configured"),
    };
    let loaded = theme::load_theme(&resolved_path)?;
    let now = Local::now();
    let target_date = match date {
        Some(d) => NaiveDate::parse_from_str(&d, "%Y-%m-%d")
            .with_context(|| format!("invalid date '{d}', expected YYYY-MM-DD"))?,
        None => now.date_naive(),
    };

    let solar_today = solar::solar_data_for_config(target_date, &cfg)?;
    let current = scheduler::evaluate(&loaded, &cfg, now)?;
    let timeline = scheduler::daily_timeline(&loaded, &cfg, target_date, now)?;
    let login_ready = setter::is_login_sync_initialized(&cfg.wallpaper.login_wallpaper_path);

    if json {
        let payload = InfoPayload {
            theme_name: loaded.name.clone(),
            display_name: loaded.display_label(),
            source_path: loaded.source_path.clone(),
            image_dir: loaded.image_dir.clone(),
            image_credits: loaded.config.image_credits.clone(),
            four_segments: loaded.config.has_four_segments(),
            day_highlight_path: loaded.image_path(loaded.config.default_day_highlight()),
            night_highlight_path: loaded.image_path(loaded.config.default_night_highlight()),
            mode: cfg.mode,
            paused: cfg.paused,
            latitude: cfg.location.latitude,
            longitude: cfg.location.longitude,
            login_sync_initialized: login_ready,
            solar: solar_today,
            current,
            timeline,
        };
        println!("{}", serde_json::to_string_pretty(&payload)?);
        return Ok(());
    }

    println!(
        "Theme:   {} ({})",
        loaded.name,
        loaded.source_path.display()
    );
    if let Some(credits) = &loaded.config.image_credits {
        println!("Credits: {credits}");
    }
    println!(
        "Mode:    {:?} | Lat: {:.4}, Lon: {:.4} | Date: {}",
        cfg.mode, cfg.location.latitude, cfg.location.longitude, target_date
    );
    println!(
        "Solar:   Dawn={} Sunrise={} GoldenEnd={} Noon={} GoldenStart={} Sunset={} Dusk={}",
        fmt_opt_time(solar_today.dawn),
        fmt_opt_time(solar_today.sunrise),
        fmt_opt_time(solar_today.golden_hour_end),
        solar_today.solar_noon.format("%H:%M"),
        fmt_opt_time(solar_today.golden_hour),
        fmt_opt_time(solar_today.sunset),
        fmt_opt_time(solar_today.dusk),
    );
    println!(
        "Current: [{}] {} -> next switch at {}",
        current.segment.label_zh(),
        current.image_filename,
        current.next_update.format("%Y-%m-%d %H:%M:%S")
    );
    println!("\n24-hour Schedule:");
    for entry in &timeline {
        let mark = if entry.is_current { "=>" } else { "  " };
        println!(
            "{} {:<4} {} ~ {}  (id={:>2}) {}",
            mark,
            entry.segment.label_zh(),
            entry.start.format("%m-%d %H:%M"),
            entry.end.format("%m-%d %H:%M"),
            entry.image_id,
            entry.image_filename
        );
    }

    Ok(())
}

fn fmt_opt_time(dt: Option<chrono::DateTime<Local>>) -> String {
    dt.map(|t| t.format("%H:%M").to_string())
        .unwrap_or_else(|| "--:--".to_string())
}

fn cmd_locate(save: bool, json: bool) -> Result<()> {
    let loc = locate::fetch_ip_location()?;
    if save {
        let mut cfg = Config::load()?;
        cfg.location.latitude = loc.latitude;
        cfg.location.longitude = loc.longitude;
        cfg.save()?;
        let _ = daemon::notify_reload();
    }
    if json {
        println!("{}", serde_json::to_string_pretty(&loc)?);
    } else {
        println!(
            "Location ({}): {:.4}, {:.4} ({}, {})",
            loc.source,
            loc.latitude,
            loc.longitude,
            loc.city.as_deref().unwrap_or("Unknown"),
            loc.country.as_deref().unwrap_or("Unknown")
        );
        if save {
            println!("Saved coordinates to {}", config::config_path()?.display());
        }
    }
    Ok(())
}

fn cmd_service(action: ServiceAction) -> Result<()> {
    match action {
        ServiceAction::Install { enable } => {
            let path = service::install_user_service(enable)?;
            println!("Installed systemd user service at {}", path.display());
            if enable {
                println!("Enabled and started {}.", service::SERVICE_NAME);
            } else {
                println!(
                    "Run `systemctl --user enable --now {}` to start it.",
                    service::SERVICE_NAME
                );
            }
            Ok(())
        }
        ServiceAction::Uninstall => {
            service::uninstall_user_service()?;
            println!("Uninstalled {}.", service::SERVICE_NAME);
            Ok(())
        }
        ServiceAction::PrintLoginSetup => {
            print!("{}", service::print_login_setup_script()?);
            Ok(())
        }
    }
}

fn cmd_gui() -> Result<()> {
    let mut candidates: Vec<PathBuf> = Vec::new();

    candidates.push(
        config::home_dir()?
            .join(".local")
            .join("bin")
            .join("ddw-gui"),
    );
    if let Ok(exe) = env::current_exe()
        && let Some(dir) = exe.parent()
    {
        candidates.push(dir.join("ddw-gui"));
    }
    // 只有开发构建才回落到仓库内的脚本；发布出来的二进制里没有这个路径，
    // 不会把开发机目录结构泄漏到用户机器上。
    if cfg!(debug_assertions) {
        candidates.push(
            PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("gui")
                .join("ddw_gui.py"),
        );
    }

    for candidate in &candidates {
        if candidate.is_file() {
            return spawn_gui(candidate);
        }
    }

    spawn_gui(Path::new("ddw-gui"))
        .context("failed to launch ddw-gui (install it with ./install.sh, or pass --gui PATH)")
}

fn spawn_gui(program: &Path) -> Result<()> {
    // 用 spawn 而不是 status：GUI 是常驻窗口，`ddw gui` 应当立刻返回，
    // 否则终端会被前台进程一直占住。
    let child = Command::new(program)
        .stdin(Stdio::null())
        .spawn()
        .with_context(|| format!("failed to launch {}", program.display()))?;
    println!("Launched ddw-gui (pid={}).", child.id());
    Ok(())
}
