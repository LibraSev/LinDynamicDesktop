use crate::config::WallpaperConfig;
use anyhow::{Context, Result, bail};
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::process::Command;
use std::thread;
use std::time::Duration;

#[derive(Debug, Clone, Copy)]
pub struct ApplyTargets {
    pub desktop: bool,
    pub lock_screen: bool,
    pub login_screen: bool,
}

impl ApplyTargets {
    pub fn all_enabled(cfg: &WallpaperConfig) -> Self {
        Self {
            desktop: true,
            lock_screen: cfg.sync_lock_screen,
            login_screen: cfg.sync_login_screen,
        }
    }

    pub fn desktop_only() -> Self {
        Self {
            desktop: true,
            lock_screen: false,
            login_screen: false,
        }
    }

    pub fn lock_only() -> Self {
        Self {
            desktop: false,
            lock_screen: true,
            login_screen: false,
        }
    }

    pub fn login_only() -> Self {
        Self {
            desktop: false,
            lock_screen: false,
            login_screen: true,
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct ApplyReport {
    pub desktop_applied: bool,
    pub lock_applied: bool,
    pub login_applied: bool,
    pub warnings: Vec<String>,
}

pub fn apply_wallpaper(
    image_path: &Path,
    cfg: &WallpaperConfig,
    targets: ApplyTargets,
    retry_desktop: bool,
) -> Result<ApplyReport> {
    let abs_path = fs::canonicalize(image_path)
        .with_context(|| format!("wallpaper image not found: {}", image_path.display()))?;

    let mut report = ApplyReport::default();

    if targets.desktop {
        apply_desktop_with_retry(&abs_path, cfg, retry_desktop)?;
        report.desktop_applied = true;
    }

    if targets.lock_screen {
        match apply_lock_screen(&abs_path) {
            Ok(()) => report.lock_applied = true,
            Err(e) => {
                if !targets.desktop && !targets.login_screen {
                    return Err(e);
                }
                report
                    .warnings
                    .push(format!("lock screen sync failed: {e}"));
            }
        }
    }

    if targets.login_screen {
        match apply_login_screen(&abs_path, &cfg.login_wallpaper_path) {
            Ok(true) => report.login_applied = true,
            Ok(false) => {
                let msg = format!(
                    "login screen sync skipped: {} is not writable yet (run `ddw service print-login-setup` for one-time setup)",
                    cfg.login_wallpaper_path
                        .parent()
                        .unwrap_or(Path::new("/var/lib/ddw"))
                        .display()
                );
                if !targets.desktop && !targets.lock_screen {
                    bail!(msg);
                }
                report.warnings.push(msg);
            }
            Err(e) => {
                if !targets.desktop && !targets.lock_screen {
                    return Err(e);
                }
                report
                    .warnings
                    .push(format!("login screen sync failed: {e}"));
            }
        }
    }

    Ok(report)
}

fn apply_desktop_with_retry(abs_path: &Path, cfg: &WallpaperConfig, retry: bool) -> Result<()> {
    let max_attempts = if retry { 5 } else { 1 };
    let mut last_err = None;

    for attempt in 1..=max_attempts {
        match apply_desktop_once(abs_path, cfg, retry) {
            Ok(()) => return Ok(()),
            Err(e) => {
                let detail = format!("{e:#}");
                last_err = Some(e);
                if attempt < max_attempts {
                    let delay = Duration::from_secs(1 << (attempt - 1).min(3));
                    eprintln!(
                        "[ddw] desktop wallpaper attempt {attempt}/{max_attempts} failed: {detail}; retrying in {}s...",
                        delay.as_secs()
                    );
                    if !sleep_unless_signalled(delay) {
                        // 收到退出信号时立刻放弃重试，否则 systemd restart 会白等十几秒。
                        bail!(
                            "interrupted by a termination signal while retrying desktop wallpaper"
                        );
                    }
                }
            }
        }
    }

    Err(last_err.unwrap_or_else(|| anyhow::anyhow!("failed to set desktop wallpaper")))
}

/// 分片睡眠，期间若收到 SIGHUP/SIGTERM/SIGINT 就提前返回 false。
/// 这些信号在 daemon 里被 sigprocmask 屏蔽，因此用 sigpending 探测即可，不消耗信号。
fn sleep_unless_signalled(total: Duration) -> bool {
    const SLICE: Duration = Duration::from_millis(100);
    let mut remaining = total;
    while !remaining.is_zero() {
        if termination_signal_pending() {
            return false;
        }
        let step = remaining.min(SLICE);
        thread::sleep(step);
        remaining -= step;
    }
    !termination_signal_pending()
}

fn termination_signal_pending() -> bool {
    unsafe {
        let mut pending: libc::sigset_t = std::mem::zeroed();
        if libc::sigpending(&mut pending) != 0 {
            return false;
        }
        [libc::SIGHUP, libc::SIGTERM, libc::SIGINT]
            .iter()
            .any(|sig| libc::sigismember(&pending, *sig) == 1)
    }
}

fn apply_desktop_once(abs_path: &Path, cfg: &WallpaperConfig, verify: bool) -> Result<()> {
    let path_str = abs_path
        .to_str()
        .context("wallpaper path contains non-UTF-8 characters")?;

    let mut cmd = if let Some(custom) = &cfg.command {
        if custom.is_empty() {
            bail!("wallpaper.command cannot be empty");
        }
        let mut c = Command::new(&custom[0]);
        for arg in &custom[1..] {
            c.arg(arg.replace("%f", path_str));
        }
        c
    } else {
        let mut c = Command::new("plasma-apply-wallpaperimage");
        if let Some(fill_mode) = &cfg.fill_mode
            && !fill_mode.trim().is_empty()
        {
            c.arg("--fill-mode").arg(fill_mode.trim());
        }
        c.arg(path_str);
        c
    };

    let output = cmd
        .output()
        .with_context(|| format!("failed to spawn desktop wallpaper command {:?}", cmd))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let stdout = String::from_utf8_lossy(&output.stdout);
        bail!(
            "desktop wallpaper command exited with {}: {}{}",
            output.status,
            stdout.trim(),
            if stderr.trim().is_empty() {
                String::new()
            } else {
                format!(" | stderr: {}", stderr.trim())
            }
        );
    }

    // 只在带重试的路径（守护进程启动阶段）回读校验：那时 plasmashell 的 QML 可能还没加载完，
    // `desktops()` 是空数组，plasma-apply-wallpaperimage 的脚本空转一圈就以 0 退出。
    // 登录后守护进程往往比 plasmashell 早几百毫秒启动，正好会撞上这个窗口。
    // 正常时段切换时 plasmashell 一定已就绪，不做校验，避免把「配置延迟落盘」误判成失败。
    if verify && cfg.command.is_none() && !desktop_wallpaper_landed(abs_path) {
        bail!(
            "plasma-apply-wallpaperimage exited successfully but plasmashell did not pick up {} \
             (its containments were probably not loaded yet)",
            abs_path.display()
        );
    }

    Ok(())
}

/// 轮询等待 plasmashell 把配置真正落盘；最多约 1 秒，避免拖慢正常切换。
fn desktop_wallpaper_landed(abs_path: &Path) -> bool {
    const POLLS: usize = 10;
    const STEP: Duration = Duration::from_millis(100);

    for attempt in 0..POLLS {
        if desktop_config_references(abs_path) {
            return true;
        }
        if attempt + 1 < POLLS {
            thread::sleep(STEP);
        }
    }
    false
}

fn desktop_config_references(abs_path: &Path) -> bool {
    // 路径拿不到或文件读不到时不做判定（宁可放行，也不要在非标准环境里误报失败）。
    let Ok(config_home) = crate::config::xdg_config_home() else {
        return true;
    };
    let Ok(text) = fs::read_to_string(config_home.join("plasma-org.kde.plasma.desktop-appletsrc"))
    else {
        return true;
    };
    config_references_image(&text, abs_path)
}

fn config_references_image(text: &str, abs_path: &Path) -> bool {
    let needle = format!("file://{}", abs_path.display());
    text.lines().any(|line| {
        line.trim_start()
            .strip_prefix("Image=")
            .is_some_and(|value| value.trim() == needle)
    })
}

fn apply_lock_screen(abs_path: &Path) -> Result<()> {
    let url = format!(
        "file://{}",
        abs_path
            .to_str()
            .context("wallpaper path contains non-UTF-8 characters")?
    );

    run_kwriteconfig6(&[
        "--file",
        "kscreenlockerrc",
        "--group",
        "Greeter",
        "--key",
        "WallpaperPlugin",
        "org.kde.image",
    ])?;

    run_kwriteconfig6(&[
        "--file",
        "kscreenlockerrc",
        "--group",
        "Greeter",
        "--group",
        "Wallpaper",
        "--group",
        "org.kde.image",
        "--group",
        "General",
        "--key",
        "DynamicMode",
        "0",
    ])?;

    run_kwriteconfig6(&[
        "--file",
        "kscreenlockerrc",
        "--group",
        "Greeter",
        "--group",
        "Wallpaper",
        "--group",
        "org.kde.image",
        "--group",
        "General",
        "--key",
        "Image",
        &url,
    ])?;

    Ok(())
}

fn run_kwriteconfig6(args: &[&str]) -> Result<()> {
    let output = Command::new("kwriteconfig6")
        .args(args)
        .output()
        .context("failed to execute kwriteconfig6")?;
    if !output.status.success() {
        bail!(
            "kwriteconfig6 failed ({}): {}",
            output.status,
            String::from_utf8_lossy(&output.stderr).trim()
        );
    }
    Ok(())
}

/// Atomically copies `abs_path` to `target_path` with mode 0644 so `plasmalogin` can read it.
/// Returns `Ok(false)` when parent directory doesn't exist or isn't writable (not yet initialized).
fn apply_login_screen(abs_path: &Path, target_path: &Path) -> Result<bool> {
    let parent = match target_path.parent() {
        Some(p) if p.is_dir() => p,
        _ => return Ok(false),
    };

    let tmp_name = format!(
        ".{}.{}.tmp",
        target_path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("login.jpg"),
        std::process::id()
    );
    let tmp_path = parent.join(tmp_name);

    match fs::copy(abs_path, &tmp_path) {
        Ok(_) => {}
        Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => return Ok(false),
        Err(e) => {
            return Err(e).with_context(|| {
                format!(
                    "failed to copy {} to {}",
                    abs_path.display(),
                    tmp_path.display()
                )
            });
        }
    }

    if let Err(e) = fs::set_permissions(&tmp_path, fs::Permissions::from_mode(0o644)) {
        let _ = fs::remove_file(&tmp_path);
        return Err(e).context("failed to chmod 0644 on login wallpaper temp file");
    }

    if let Err(e) = fs::rename(&tmp_path, target_path) {
        let _ = fs::remove_file(&tmp_path);
        return Err(e)
            .with_context(|| format!("failed to atomically replace {}", target_path.display()));
    }

    Ok(true)
}

pub fn is_login_sync_initialized(target_path: &Path) -> bool {
    let Some(parent) = target_path.parent() else {
        return false;
    };
    if !parent.is_dir() {
        return false;
    }
    let probe = parent.join(format!(".ddw-probe-{}", std::process::id()));
    match fs::File::create(&probe) {
        Ok(_) => {
            let _ = fs::remove_file(&probe);
            true
        }
        Err(_) => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const TARGET: &str = "/home/u/.cache/ddw/themes/T-1/Catalina_5.jpg";

    #[test]
    fn config_reference_matches_exact_image_line() {
        let text = "[Containments][1][Wallpaper][org.kde.image][General]\nImage=file:///home/u/.cache/ddw/themes/T-1/Catalina_5.jpg\n";
        assert!(config_references_image(text, Path::new(TARGET)));
    }

    #[test]
    fn config_reference_ignores_similar_and_whitespace_variants() {
        let other = "[General]\nImage=file:///home/u/.cache/ddw/themes/T-1/Catalina_2.jpg\n";
        assert!(!config_references_image(other, Path::new(TARGET)));

        let indented = "  Image=file:///home/u/.cache/ddw/themes/T-1/Catalina_5.jpg  \n";
        assert!(config_references_image(indented, Path::new(TARGET)));

        // 前缀相同但不是同一条路径，不能误判
        let suffix = "Image=file:///home/u/.cache/ddw/themes/T-1/Catalina_5.jpg.bak\n";
        assert!(!config_references_image(suffix, Path::new(TARGET)));
    }
}
