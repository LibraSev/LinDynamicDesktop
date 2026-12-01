"""运行期词表：把界面文案从代码里搬到 locales/*.json。

语言选择顺序：DDW_LANG → LC_ALL → LC_MESSAGES → LANG → en。
中文变体（zh_CN.UTF-8 / zh / zh-Hans）统一归一化为 zh-CN。

设计约束（改动前请先读）：
- **导入期零 I/O**：install.sh 会在仓库根 import gui.widgets 生成图标，
  那时不能依赖"安装后才存在"的文件，所以加载推迟到首次 tr()。
- 缺词表时返回 key 本身，界面会明显异常但不崩；healthy() 供启动时告警。
- 语言在进程内不可变：改 DDW_LANG 后需要重启 ddw-gui。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from string import Template

DEFAULT_LOCALE = "en"
ENV_ORDER = ("DDW_LANG", "LC_ALL", "LC_MESSAGES", "LANG")

# 仓库内: <repo>/locales；安装后: <prefix>/lib/ddw/locales —— 相对位置一致
_BUNDLED_DIR = Path(__file__).resolve().parent.parent / "locales"

_locale: str | None = None
_messages: dict[str, str] = {}
_fallback: dict[str, str] = {}
_loaded = False


def locales_dir() -> Path:
    override = os.environ.get("DDW_LOCALES_DIR")
    return Path(override).expanduser() if override else _BUNDLED_DIR


def available() -> list[str]:
    tags = sorted(path.stem for path in locales_dir().glob("*.json"))
    return tags or [DEFAULT_LOCALE]


def normalize(tag: str | None) -> str | None:
    raw = (tag or "").strip()
    if not raw:
        return None
    base = raw.split(".")[0].split("@")[0].replace("_", "-")
    lower = base.lower()
    if lower in ("c", "posix"):
        return None
    known = available()
    for candidate in known:
        if candidate.lower() == lower:
            return candidate
    if lower.startswith("zh"):
        return "zh-CN" if "zh-CN" in known else None
    primary = lower.split("-")[0]
    for candidate in known:
        if candidate.split("-")[0].lower() == primary:
            return candidate
    return None


def _read(tag: str) -> dict[str, str]:
    try:
        raw = (locales_dir() / f"{tag}.json").read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return {}
    messages = data.get("messages")
    if not isinstance(messages, dict):
        return {}
    return {str(key): str(value) for key, value in messages.items()}


def _detect() -> str | None:
    for name in ENV_ORDER:
        tag = normalize(os.environ.get(name, ""))
        if tag:
            return tag
    return None


def init(locale: str | None = None) -> str:
    """幂等。显式传入 locale 时以它为准，用于测试与自检。"""
    global _locale, _messages, _fallback, _loaded
    if _loaded and locale is None:
        return _locale or DEFAULT_LOCALE
    fallback = _read(DEFAULT_LOCALE)
    tag = normalize(locale) if locale else _detect()
    tag = tag or DEFAULT_LOCALE
    merged = dict(fallback)
    if tag != DEFAULT_LOCALE:
        merged.update(_read(tag))
    _fallback, _messages, _locale, _loaded = fallback, merged, tag, True
    return tag


def seed_from_config(language: str | None) -> str:
    """GUI 启动时把配置语言写入进程环境，使 GUI 与子进程统一。

    外部显式设置的 DDW_LANG 优先（测试与临时覆盖依赖此行为）；
    配置为空表示“跟随系统”，此时不写环境变量，走系统 locale 链。
    """
    if os.environ.get("DDW_LANG", "").strip():
        return init()
    tag = normalize(language)
    if tag:
        os.environ["DDW_LANG"] = tag
    return init()


def locale() -> str:
    return init() if not _loaded else (_locale or DEFAULT_LOCALE)


def healthy() -> bool:
    return bool(init() and _messages)


def gettext(key: str) -> str:
    if not _loaded:
        init()
    return _messages.get(key) or _fallback.get(key) or key


def tr(key: str, /, **kwargs: object) -> str:
    """取词并替换 ${name}；缺参数原样保留，绝不抛异常。"""
    template = gettext(key)
    if not kwargs:
        return template
    return Template(template).safe_substitute(kwargs)
