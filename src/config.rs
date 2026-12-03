use anyhow::{Context, Result};
use chrono::NaiveTime;
use serde::{Deserialize, Serialize};
use std::env;
use std::ffi::OsStr;
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum ScheduleMode {
    #[default]
    Solar,
    Schedule,
}

impl ScheduleMode {
    /// 词表 key；`--json` 仍输出 `solar` / `schedule`，与这里无关。
    pub fn label_key(self) -> &'static str {
        match self {
            ScheduleMode::Solar => "common.mode.solar",
            ScheduleMode::Schedule => "common.mode.schedule",
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LocationConfig {
    pub latitude: f64,
    pub longitude: f64,
}

impl Default for LocationConfig {
    fn default() -> Self {
        Self {
            latitude: 39.9042,
            longitude: 116.4074,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CustomScheduleConfig {
    pub sunrise: String,
    pub sunset: String,
    #[serde(default = "default_transition_minutes")]
    pub transition_minutes: u32,
}

fn default_transition_minutes() -> u32 {
    60
}

impl Default for CustomScheduleConfig {
    fn default() -> Self {
        Self {
            sunrise: "06:30".to_string(),
            sunset: "18:30".to_string(),
            transition_minutes: default_transition_minutes(),
        }
    }
}

impl CustomScheduleConfig {
    pub fn parse_sunrise(&self) -> Result<NaiveTime> {
        parse_hh_mm(&self.sunrise)
            .with_context(|| format!("invalid schedule.sunrise time '{}'", self.sunrise))
    }

    pub fn parse_sunset(&self) -> Result<NaiveTime> {
        parse_hh_mm(&self.sunset)
            .with_context(|| format!("invalid schedule.sunset time '{}'", self.sunset))
    }
}

pub fn parse_hh_mm(value: &str) -> Result<NaiveTime> {
    NaiveTime::parse_from_str(value.trim(), "%H:%M")
        .or_else(|_| NaiveTime::parse_from_str(value.trim(), "%H:%M:%S"))
        .with_context(|| format!("expected HH:MM (24h), got '{value}'"))
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WallpaperConfig {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fill_mode: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub command: Option<Vec<String>>,
    #[serde(default = "default_true")]
    pub sync_lock_screen: bool,
    #[serde(default = "default_true")]
    pub sync_login_screen: bool,
    #[serde(default = "default_login_wallpaper_path")]
    pub login_wallpaper_path: PathBuf,
}

fn default_true() -> bool {
    true
}

fn default_login_wallpaper_path() -> PathBuf {
    PathBuf::from("/var/lib/ddw/login.jpg")
}

impl Default for WallpaperConfig {
    fn default() -> Self {
        Self {
            fill_mode: None,
            command: None,
            sync_lock_screen: true,
            sync_login_screen: true,
            login_wallpaper_path: default_login_wallpaper_path(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Config {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub theme_path: Option<PathBuf>,
    #[serde(default)]
    pub mode: ScheduleMode,
    /// 暂停 daemon 的自动切换（仍可用 `ddw apply` 手动应用一次）。
    #[serde(default, skip_serializing_if = "is_false")]
    pub paused: bool,
    #[serde(default)]
    pub location: LocationConfig,
    #[serde(default)]
    pub schedule: CustomScheduleConfig,
    #[serde(default)]
    pub wallpaper: WallpaperConfig,
    /// GUI 界面语言；空串表示跟随系统。Rust 只负责保存与往返，不据此切换语言。
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub language: String,
    /// GUI 外观：空串=跟随系统，`dark` / `light`。
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub theme: String,
}

fn is_false(value: &bool) -> bool {
    !*value
}

impl Default for Config {
    fn default() -> Self {
        Self {
            theme_path: None,
            mode: ScheduleMode::Solar,
            paused: false,
            location: LocationConfig::default(),
            schedule: CustomScheduleConfig::default(),
            wallpaper: WallpaperConfig::default(),
            language: String::new(),
            theme: String::new(),
        }
    }
}

pub fn home_dir() -> Result<PathBuf> {
    env::var_os("HOME")
        .map(PathBuf::from)
        .context("HOME environment variable is not set")
}

/// `$XDG_CONFIG_HOME`，未设置时回退 `$HOME/.config`。
/// systemd 用户单元也读这个变量，路径工具必须一致，否则会出现「GUI 说未安装 / systemctl 说 active」。
pub fn xdg_config_home() -> Result<PathBuf> {
    let home = home_dir()?;
    Ok(config_home_from(
        env::var_os("XDG_CONFIG_HOME").as_deref(),
        &home,
    ))
}

fn config_home_from(xdg: Option<&OsStr>, home: &Path) -> PathBuf {
    match xdg.filter(|value| !value.is_empty()) {
        Some(dir) => PathBuf::from(dir),
        None => home.join(".config"),
    }
}

pub fn config_dir() -> Result<PathBuf> {
    Ok(xdg_config_home()?.join("ddw"))
}

pub fn config_path() -> Result<PathBuf> {
    Ok(config_dir()?.join("config.toml"))
}

pub fn cache_dir() -> Result<PathBuf> {
    if let Some(dir) = env::var_os("XDG_CACHE_HOME").filter(|v| !v.is_empty()) {
        Ok(PathBuf::from(dir).join("ddw").join("themes"))
    } else {
        Ok(home_dir()?.join(".cache").join("ddw").join("themes"))
    }
}

pub fn pid_path() -> Result<PathBuf> {
    if let Some(dir) = env::var_os("XDG_RUNTIME_DIR").filter(|v| !v.is_empty()) {
        Ok(PathBuf::from(dir).join("ddw.pid"))
    } else {
        Ok(env::temp_dir().join(format!("ddw-{}.pid", unsafe { libc::geteuid() })))
    }
}

impl Config {
    pub fn load() -> Result<Self> {
        let path = config_path()?;
        Self::load_from(&path)
    }

    pub fn load_from(path: &Path) -> Result<Self> {
        if !path.exists() {
            return Ok(Self::default());
        }
        let raw = fs::read_to_string(path)
            .with_context(|| format!("failed to read config file {}", path.display()))?;
        let cfg: Self = toml::from_str(&raw)
            .with_context(|| format!("failed to parse config file {}", path.display()))?;
        cfg.validate()?;
        Ok(cfg)
    }

    pub fn validate(&self) -> Result<()> {
        if !(-90.0..=90.0).contains(&self.location.latitude) {
            anyhow::bail!(
                "location.latitude must be between -90 and 90, got {}",
                self.location.latitude
            );
        }
        if !(-180.0..=180.0).contains(&self.location.longitude) {
            anyhow::bail!(
                "location.longitude must be between -180 and 180, got {}",
                self.location.longitude
            );
        }
        self.schedule.parse_sunrise()?;
        self.schedule.parse_sunset()?;
        Ok(())
    }

    pub fn save(&self) -> Result<PathBuf> {
        let path = config_path()?;
        self.save_to(&path)?;
        Ok(path)
    }

    pub fn save_to(&self, path: &Path) -> Result<()> {
        self.validate()?;
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).with_context(|| {
                format!("failed to create config directory {}", parent.display())
            })?;
        }
        let content = toml::to_string_pretty(self).context("failed to serialize config")?;
        let tmp = path.with_extension("toml.tmp");
        fs::write(&tmp, content)
            .with_context(|| format!("failed to write temp config {}", tmp.display()))?;
        fs::rename(&tmp, path)
            .with_context(|| format!("failed to rename temp config to {}", path.display()))?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip_config_toml() {
        let dir = env::temp_dir().join(format!("ddw-cfg-test-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("config.toml");

        let mut cfg = Config {
            theme_path: Some(PathBuf::from("/home/user/Themes/Mojave_Desert.ddw")),
            mode: ScheduleMode::Schedule,
            ..Config::default()
        };
        cfg.location.latitude = 31.2304;
        cfg.location.longitude = 121.4737;
        cfg.schedule.sunrise = "06:15".to_string();
        cfg.schedule.sunset = "18:45".to_string();
        cfg.wallpaper.fill_mode = Some("preserveAspectCrop".to_string());
        cfg.language = "zh-CN".to_string();
        cfg.theme = "dark".to_string();

        cfg.save_to(&path).unwrap();
        let loaded = Config::load_from(&path).unwrap();
        assert_eq!(loaded.theme_path, cfg.theme_path);
        assert_eq!(loaded.mode, ScheduleMode::Schedule);
        assert_eq!(loaded.language, "zh-CN");
        assert_eq!(loaded.theme, "dark");
        assert_eq!(loaded.schedule.sunrise, "06:15");
        assert_eq!(
            loaded.wallpaper.fill_mode.as_deref(),
            Some("preserveAspectCrop")
        );
        assert!(loaded.wallpaper.sync_lock_screen);
        assert!(loaded.wallpaper.sync_login_screen);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn config_home_prefers_xdg_config_home() {
        let home = Path::new("/home/tester");
        assert_eq!(
            config_home_from(Some(OsStr::new("/tmp/xdg")), home),
            PathBuf::from("/tmp/xdg")
        );
        // 空字符串按未设置处理，与 XDG 规范一致。
        assert_eq!(
            config_home_from(Some(OsStr::new("")), home),
            PathBuf::from("/home/tester/.config")
        );
        assert_eq!(
            config_home_from(None, home),
            PathBuf::from("/home/tester/.config")
        );
    }

    #[test]
    fn default_language_and_theme_are_not_written() {
        let dir = env::temp_dir().join(format!("ddw-cfg-empty-test-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("config.toml");

        Config::default().save_to(&path).unwrap();
        let raw = fs::read_to_string(&path).unwrap();
        assert!(!raw.contains("language"), "raw={raw}");
        assert!(!raw.contains("theme"), "raw={raw}");
        let loaded = Config::load_from(&path).unwrap();
        assert_eq!(loaded.language, "");
        assert_eq!(loaded.theme, "");

        let _ = fs::remove_dir_all(&dir);
    }
}
