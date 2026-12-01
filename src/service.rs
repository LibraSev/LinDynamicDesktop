use crate::config::{self, Config};
use anyhow::{Context, Result, bail};
use std::env;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

pub const SERVICE_NAME: &str = "ddw.service";

pub fn user_unit_path() -> Result<PathBuf> {
    Ok(config::home_dir()?
        .join(".config")
        .join("systemd")
        .join("user")
        .join(SERVICE_NAME))
}

pub fn render_user_unit(binary_path: &str) -> String {
    format!(
        r#"[Unit]
Description=Dynamic Desktop Wallpaper (.ddw) Daemon for KDE Plasma
PartOf=graphical-session.target
After=graphical-session.target plasma-plasmashell.service

[Service]
Type=simple
ExecStart={binary_path} daemon
ExecReload=/bin/kill -HUP $MAINPID
Restart=on-failure
RestartSec=5

[Install]
WantedBy=plasma-workspace.target
"#
    )
}

pub fn install_user_service(enable: bool) -> Result<PathBuf> {
    let unit_path = user_unit_path()?;
    if let Some(parent) = unit_path.parent() {
        fs::create_dir_all(parent)
            .with_context(|| format!("failed to create {}", parent.display()))?;
    }

    let binary_path = preferred_binary_path()?;
    let unit_content = render_user_unit(&binary_path);
    fs::write(&unit_path, unit_content)
        .with_context(|| format!("failed to write {}", unit_path.display()))?;

    run_systemctl_user(&["daemon-reload"])?;
    if enable {
        run_systemctl_user(&["enable", "--now", SERVICE_NAME])?;
    }

    Ok(unit_path)
}

pub fn uninstall_user_service() -> Result<()> {
    let _ = run_systemctl_user(&["disable", "--now", SERVICE_NAME]);
    let unit_path = user_unit_path()?;
    if unit_path.exists() {
        fs::remove_file(&unit_path)
            .with_context(|| format!("failed to remove {}", unit_path.display()))?;
    }
    let _ = run_systemctl_user(&["daemon-reload"]);
    Ok(())
}

pub fn print_login_setup_script() -> Result<String> {
    let cfg = Config::load()?;
    let user = env::var("USER").unwrap_or_else(|_| "YOUR_USER".to_string());
    let home = config::home_dir()?;
    let bin_path = preferred_binary_path()?;
    let login_path = cfg.wallpaper.login_wallpaper_path;
    let login_dir = login_path
        .parent()
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/var/lib/ddw"));

    let script = format!(
        r#"#!/usr/bin/env bash
# 一次性初始化 Plasma Login Manager (plasma-login-manager) 动态登录界面壁纸
# 初始化完成后，ddw 日常更新登录界面壁纸无需任何 sudo 权限。
set -euo pipefail

# 1. 创建可由当前用户写入、plasmalogin 用户可读的共享目录
sudo install -d -m 755 -o "{user}" -g "$(id -gn {user})" "{login_dir}"

# 2. 立即生成当前时段对应的登录壁纸文件
"{bin_path}" apply --login-only

# 3. 备份并更新 /etc/plasmalogin.conf 指向固定路径 file://{login_path}
sudo cp -n /etc/plasmalogin.conf /etc/plasmalogin.conf.ddw.bak || true
sudo kwriteconfig6 --file /etc/plasmalogin.conf \
  --group Greeter --group Wallpaper --group org.kde.image --group General \
  --key DynamicMode 0
sudo kwriteconfig6 --file /etc/plasmalogin.conf \
  --group Greeter --group Wallpaper --group org.kde.image --group General \
  --key Image "file://{login_path}"

# 4. (可选推荐) 安装开机前置 oneshot 服务，确保冷开机尚未登录时也是当前太阳时段画面
sudo tee /etc/systemd/system/ddw-login.service >/dev/null <<'EOF'
[Unit]
Description=Refresh DDW wallpaper before Plasma Login Manager starts
Before=plasmalogin.service
After=local-fs.target

[Service]
Type=oneshot
User={user}
Environment=HOME={home}
ExecStart={bin_path} apply --login-only

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable ddw-login.service

echo "登录界面动态壁纸初始化完成！"
"#,
        user = user,
        home = home.display(),
        bin_path = bin_path,
        login_dir = login_dir.display(),
        login_path = login_path.display(),
    );

    Ok(script)
}

fn preferred_binary_path() -> Result<String> {
    let local_bin = config::home_dir()?.join(".local").join("bin").join("ddw");
    if local_bin.exists() {
        return Ok(local_bin.to_string_lossy().into_owned());
    }
    let current = env::current_exe().context("failed to determine current executable path")?;
    Ok(current.to_string_lossy().into_owned())
}

fn run_systemctl_user(args: &[&str]) -> Result<()> {
    let output = Command::new("systemctl")
        .arg("--user")
        .args(args)
        .output()
        .context("failed to run systemctl --user")?;
    if !output.status.success() {
        bail!(
            "systemctl --user {} failed: {}",
            args.join(" "),
            String::from_utf8_lossy(&output.stderr).trim()
        );
    }
    Ok(())
}
