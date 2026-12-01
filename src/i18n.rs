//! 单一日程表驱动的轻量国际化。
//!
//! 词表是仓库根 `locales/<tag>.json`，用 `include_str!` 编译期嵌入，
//! 因此二进制自包含、安装时无需分发 JSON；改文案需要重新编译。
//!
//! 语言选择顺序：`DDW_LANG` → `LC_ALL` → `LC_MESSAGES` → `LANG` → `en`。
//! 缺失 key 回落到英文；再做缺失就原样返回 key，绝不 panic。

use std::collections::HashMap;
use std::sync::OnceLock;

/// 新增一门语言 = 这里加一行 + 放一个 `locales/<tag>.json`。
const BAKED: &[(&str, &str)] = &[
    ("en", include_str!("../locales/en.json")),
    ("zh-CN", include_str!("../locales/zh-CN.json")),
];

const DEFAULT_LOCALE: &str = "en";
const ENV_ORDER: [&str; 4] = ["DDW_LANG", "LC_ALL", "LC_MESSAGES", "LANG"];

pub struct Catalog {
    locale: &'static str,
    messages: HashMap<String, String>,
}

impl Catalog {
    fn load(locale: &'static str) -> Self {
        // 先铺英文再覆盖目标语言：缺键时自动回落英文，而不是显示原始 key。
        let mut messages = HashMap::new();
        for tag in [DEFAULT_LOCALE, locale] {
            if let Some((_, raw)) = BAKED.iter().find(|(candidate, _)| *candidate == tag) {
                messages.extend(parse_messages(raw));
            }
        }
        Self { locale, messages }
    }

    pub fn locale(&self) -> &'static str {
        self.locale
    }

    pub fn get(&self, key: &str) -> Option<&str> {
        self.messages.get(key).map(String::as_str)
    }

    /// 替换 `${name}` 占位符；未提供的占位符原样保留（可见、可断言、不崩）。
    pub fn render(&self, key: &str, args: &[(&str, &str)]) -> String {
        let template = self.get(key).unwrap_or(key);
        let mut out = String::with_capacity(template.len() + 32);
        let mut rest = template;
        while let Some(start) = rest.find("${") {
            out.push_str(&rest[..start]);
            let after = &rest[start + 2..];
            match after.find('}') {
                Some(end) => {
                    let name = &after[..end];
                    match args.iter().find(|(candidate, _)| *candidate == name) {
                        Some((_, value)) => out.push_str(value),
                        None => out.push_str(&rest[start..start + 2 + end + 1]),
                    }
                    rest = &after[end + 1..];
                }
                None => {
                    out.push_str(&rest[start..]);
                    rest = "";
                }
            }
        }
        out.push_str(rest);
        out
    }
}

fn parse_messages(raw: &str) -> Vec<(String, String)> {
    let Ok(value) = serde_json::from_str::<serde_json::Value>(raw) else {
        return Vec::new();
    };
    value
        .get("messages")
        .and_then(|messages| messages.as_object())
        .map(|messages| {
            messages
                .iter()
                .filter_map(|(key, value)| {
                    value.as_str().map(|text| (key.clone(), text.to_string()))
                })
                .collect()
        })
        .unwrap_or_default()
}

static ACTIVE: OnceLock<Catalog> = OnceLock::new();
static ENGLISH: OnceLock<Catalog> = OnceLock::new();

fn active() -> &'static Catalog {
    ACTIVE.get_or_init(|| Catalog::load(detect_locale()))
}

/// 幂等；返回实际生效的语言标签。
pub fn init() -> &'static str {
    active().locale()
}

#[allow(dead_code)] // 预留给 --version / 自检输出
pub fn locale() -> &'static str {
    active().locale()
}

pub fn t(key: &str) -> &str {
    active().get(key).unwrap_or(key)
}

pub fn t_args(key: &str, args: &[(&str, &str)]) -> String {
    active().render(key, args)
}

/// 固定英文：daemon 日志、systemd 单元等需要稳定可 grep 的输出走这里。
pub fn t_en(key: &str) -> &str {
    ENGLISH
        .get_or_init(|| Catalog::load(DEFAULT_LOCALE))
        .get(key)
        .unwrap_or(key)
}

#[allow(dead_code)] // 预留给 --help 本地化与后续语言
pub fn has(key: &str) -> bool {
    active().get(key).is_some()
}

#[allow(dead_code)]
pub fn available() -> Vec<&'static str> {
    BAKED.iter().map(|(tag, _)| *tag).collect()
}

pub fn detect_locale() -> &'static str {
    detect_from(|name| std::env::var(name).ok())
}

/// 纯函数，便于单测注入环境；不碰 `env::set_var`（edition 2024 下是 unsafe）。
fn detect_from<F>(lookup: F) -> &'static str
where
    F: Fn(&str) -> Option<String>,
{
    for name in ENV_ORDER {
        if let Some(raw) = lookup(name)
            && let Some(tag) = normalize(&raw)
        {
            return tag;
        }
    }
    DEFAULT_LOCALE
}

/// `zh_CN.UTF-8` / `zh_CN` / `zh` / `zh-Hans` → `zh-CN`；`en_US.UTF-8` → `en`；
/// `C` / `POSIX` / 空值 → `None`（视为未设置）。
pub fn normalize(raw: &str) -> Option<&'static str> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    let base = trimmed.split(['.', '@']).next().unwrap_or(trimmed);
    let canonical = base.replace('_', "-");
    let lower = canonical.to_ascii_lowercase();
    if lower == "c" || lower == "posix" {
        return None;
    }
    if let Some((tag, _)) = BAKED
        .iter()
        .find(|(tag, _)| tag.eq_ignore_ascii_case(&canonical))
    {
        return Some(tag);
    }
    if lower.starts_with("zh") {
        return BAKED
            .iter()
            .find(|(tag, _)| *tag == "zh-CN")
            .map(|(tag, _)| *tag);
    }
    let primary = lower.split('-').next().unwrap_or(&lower);
    BAKED
        .iter()
        .find(|(tag, _)| *tag == primary)
        .map(|(tag, _)| *tag)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env(pairs: &[(&str, &str)]) -> HashMap<String, String> {
        pairs
            .iter()
            .map(|(key, value)| (key.to_string(), value.to_string()))
            .collect()
    }

    #[test]
    fn ddw_lang_wins_over_locale_vars() {
        let vars = env(&[("DDW_LANG", "zh_CN.UTF-8"), ("LC_ALL", "en_US.UTF-8")]);
        assert_eq!(detect_from(|name| vars.get(name).cloned()), "zh-CN");
    }

    #[test]
    fn locale_chain_skips_empty_values() {
        let vars = env(&[
            ("LC_ALL", ""),
            ("LC_MESSAGES", "zh_CN"),
            ("LANG", "en_US.UTF-8"),
        ]);
        assert_eq!(detect_from(|name| vars.get(name).cloned()), "zh-CN");
    }

    #[test]
    fn c_and_posix_are_ignored() {
        assert_eq!(normalize("C"), None);
        assert_eq!(normalize("POSIX"), None);
        assert_eq!(normalize("  "), None);
    }

    #[test]
    fn chinese_variants_collapse_to_zh_cn() {
        for raw in ["zh", "zh_CN", "zh_CN.UTF-8", "zh-Hans"] {
            assert_eq!(normalize(raw), Some("zh-CN"), "raw={raw}");
        }
        assert_eq!(normalize("en_US.UTF-8"), Some("en"));
    }

    #[test]
    fn render_substitutes_known_placeholders() {
        let catalog = Catalog::load(DEFAULT_LOCALE);
        let text = catalog.render("cli.info.theme", &[("name", "T"), ("path", "/p")]);
        assert!(text.contains('T') && text.contains("/p"), "got {text}");
        assert!(!text.contains("${"), "unsubstituted placeholder in {text}");
    }

    #[test]
    fn render_keeps_unknown_placeholders_visible() {
        let catalog = Catalog::load(DEFAULT_LOCALE);
        let text = catalog.render("cli.info.theme", &[("name", "T")]);
        assert!(text.contains("${path}"), "got {text}");
        assert!(text.contains('T'));
    }

    #[test]
    fn unknown_key_returns_key() {
        let catalog = Catalog::load(DEFAULT_LOCALE);
        assert_eq!(catalog.render("no.such.key", &[]), "no.such.key");
    }

    #[test]
    fn catalogs_have_identical_keys() {
        let en = Catalog::load("en");
        let zh = Catalog::load("zh-CN");
        let mut english: Vec<&String> = en.messages.keys().collect();
        let mut chinese: Vec<&String> = zh.messages.keys().collect();
        english.sort();
        chinese.sort();
        assert_eq!(english, chinese);
    }
}
