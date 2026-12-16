use crate::config::{self, Config};
use anyhow::{Context, Result, bail};
use std::env;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

pub const SERVICE_NAME: &str = "ddw.service";

pub fn user_unit_path() -> Result<PathBuf> {
    Ok(config::xdg_config_home()?
        .join("systemd")
        .join("user")
        .join(SERVICE_NAME))
}

pub fn render_user_unit(binary_path: &str) -> String {
    format!(
        r#"[Unit]
Description=Dynamic Desktop Wallpaper (.ddw) Daemon for KDE Plasma
PartOf=graphical-session.target
# 不要加 After=graphical-session.target：本单元由 plasma-workspace.target 拉起，
# 而 plasma-workspace.target 是 Before=graphical-session.target，两者叠加会构成
# ddw -> plasma-workspace -> graphical-session -> ddw 的排序环。systemd 遇到排序环
# 会直接删掉 ddw.service/start，表现为登录后守护进程根本没有启动。
After=plasma-plasmashell.service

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

LOGIN_DIR="{login_dir}"

# 0. 安全阀：只允许写 ddw 自己的目录，避免 login_wallpaper_path 被配成系统目录后覆盖它
if [[ "$LOGIN_DIR" != "/var/lib/ddw" && "${{1:-}}" != "--force" ]]; then
  echo "拒绝执行：login_wallpaper_path 指向 $LOGIN_DIR，不在 /var/lib/ddw 白名单内。" >&2
  echo "如确认要覆盖该目录，请加 --force 重新运行。" >&2
  exit 1
fi

# 1. 创建可由当前用户写入、plasmalogin 用户可读的共享目录
sudo install -d -m 755 -o "{user}" -g "$(id -gn {user})" "$LOGIN_DIR"

# 2. 带时间戳备份 /etc/plasmalogin.conf，并记录原始属主（sudo 写入会把它变成 root）
CONF=/etc/plasmalogin.conf
ORIG_OWNER=""
if sudo test -f "$CONF"; then
  ORIG_OWNER="$(sudo stat -c '%U:%G' "$CONF")"
  sudo cp -a "$CONF" "$CONF.ddw.bak.$(date +%Y%m%d%H%M%S)"
  echo "已备份 $CONF（原属主 $ORIG_OWNER）"
fi

# 3. 立即生成当前时段对应的登录壁纸文件
"{bin_path}" apply --login-only

# 4. 更新 plasmalogin.conf 指向固定路径
sudo kwriteconfig6 --file "$CONF" \
  --group Greeter --group Wallpaper --group org.kde.image --group General \
  --key DynamicMode 0
sudo kwriteconfig6 --file "$CONF" \
  --group Greeter --group Wallpaper --group org.kde.image --group General \
  --key Image "file://{login_path}"

# 5. 写后校验：kwriteconfig6 失败不一定返回非零，必须回读确认
if ! sudo grep -q "file://{login_path}" "$CONF"; then
  echo "写入失败：$CONF 中未找到 file://{login_path}" >&2
  exit 1
fi
# 恢复原属主，避免 plasmalogin 读不到配置
if [[ -n "$ORIG_OWNER" ]]; then
  sudo chown "$ORIG_OWNER" "$CONF"
fi

# 6. (可选推荐) 安装开机前置 oneshot 服务，确保冷开机尚未登录时也是当前太阳时段画面
sudo tee /etc/systemd/system/ddw-login.service >/dev/null <<'EOF'
[Unit]
Description=Refresh LinDynamicDesktop wallpaper before Plasma Login Manager starts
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

# 7. 定时器：注销后无人登录的时段里也每 15 分钟刷新一次 login.jpg，
#    否则整夜停在登录界面时那一屏会停在上一个时段（没有用户会话也就没有守护进程）。
sudo tee /etc/systemd/system/ddw-login-refresh.service >/dev/null <<'EOF'
[Unit]
Description=Refresh LinDynamicDesktop login wallpaper (also while nobody is logged in)

[Service]
Type=oneshot
User={user}
Environment=HOME={home}
ExecStart={bin_path} apply --login-only
EOF

sudo tee /etc/systemd/system/ddw-login-refresh.timer >/dev/null <<'EOF'
[Unit]
Description=Refresh LinDynamicDesktop login wallpaper every 15 minutes

[Timer]
OnCalendar=*:0/15
Persistent=true
AccuracySec=1min

[Install]
WantedBy=timers.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now ddw-login-refresh.timer

echo "登录界面动态壁纸初始化完成！"
echo "回滚方式："
echo "  sudo systemctl disable --now ddw-login-refresh.timer"
echo "  sudo systemctl disable --now ddw-login.service"
echo "  sudo rm -f /etc/systemd/system/ddw-login.service \\"
echo "             /etc/systemd/system/ddw-login-refresh.service \\"
echo "             /etc/systemd/system/ddw-login-refresh.timer && sudo systemctl daemon-reload"
echo "  sudo cp -a $CONF.ddw.bak.<时间戳> $CONF && sudo chown ${{ORIG_OWNER:-nobody:nobody}} $CONF"
echo "  sudo rm -rf $LOGIN_DIR"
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unit_path_follows_xdg_config_home() {
        // 不直接改进程环境（测试并发），只校验目录结构与 systemd 的读取位置一致。
        let path = user_unit_path().unwrap();
        assert!(
            path.ends_with("systemd/user/ddw.service"),
            "path={}",
            path.display()
        );
    }

    #[test]
    fn login_setup_script_installs_refresh_timer() {
        // 注销后停在登录界面时没有守护进程，靠这个定时器继续刷新 login.jpg。
        let script = print_login_setup_script().unwrap();
        assert!(script.contains("ddw-login-refresh.service"));
        assert!(script.contains("ddw-login-refresh.timer"));
        assert!(script.contains("OnCalendar=*:0/15"));
        assert!(script.contains("WantedBy=timers.target"));
        assert!(script.contains("enable --now ddw-login-refresh.timer"));
    }

    #[test]
    fn unit_template_runs_daemon_subcommand() {
        let unit = render_user_unit("/usr/local/bin/ddw");
        assert!(unit.contains("ExecStart=/usr/local/bin/ddw daemon"));
        assert!(unit.contains("WantedBy=plasma-workspace.target"));
        // 排序环回归保护：被 plasma-workspace.target 拉起的单元不能再 After 它后面的
        // graphical-session.target，否则 systemd 会丢弃启动任务（见模板内注释）。
        // 注释里允许出现该字符串，所以只看非注释行。
        let effective: String = unit
            .lines()
            .filter(|line| !line.trim_start().starts_with('#'))
            .collect::<Vec<_>>()
            .join("\n");
        assert!(
            !effective.contains("After=graphical-session.target"),
            "unit would create an ordering cycle with plasma-workspace.target"
        );
    }
}
