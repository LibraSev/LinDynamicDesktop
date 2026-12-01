"""GUI 主题：跟随系统 / 深色 / 浅色，并提供统一的颜色表。

设计要点：
- 所有颜色集中在这里，业务代码不再散落硬编码浅色值；
- `apply()` 用 Fusion + QPalette + 应用级 QSS 三层，菜单/滚动条/弹窗都会跟随；
- 内联 stylesheet 与 QPainter 自绘部件不会自动重算，`changed` 信号用于通知它们刷新。
"""

from __future__ import annotations

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPalette
from PyQt6.QtWidgets import QApplication, QStyleFactory

AUTO = ""
DARK = "dark"
LIGHT = "light"
VALID = (AUTO, DARK, LIGHT)


class _Signals(QObject):
    changed = pyqtSignal(str)


_signals = _Signals()
changed = _signals.changed

_theme: str = AUTO

# 语义色相在深浅两套里保持一致，只调整明度，避免"换个主题就认不出时段"。
LIGHT_COLORS: dict[str, str] = {
    "window": "#f6f6f6",
    "window_text": "#1f2937",
    "base": "#ffffff",
    "alternate_base": "#f3f4f6",
    "text": "#1f2937",
    "placeholder": "#6b7280",
    "button": "#f0f0f0",
    "button_text": "#1f2937",
    "highlight": "#2563eb",
    "highlight_text": "#ffffff",
    "menu_bg": "#f6f6f6",
    "menu_fg": "#1f2937",
    "menu_border": "#d1d5db",
    "menu_hi": "#2563eb",
    "menu_hi_fg": "#ffffff",
    "menu_disabled": "#9ca3af",
    "tooltip_bg": "#ffffe1",
    "tooltip_fg": "#1f2937",
    "scroll_handle": "#c0c0c0",
    "segment_sunrise": "#f59e0b",
    "segment_day": "#38bdf8",
    "segment_sunset": "#fb7185",
    "segment_night": "#6366f1",
    "border": "#b6bcc6",
    "badge_error_bg": "#dc2626",
    "badge_error_fg": "#ffffff",
    "badge_current_bg": "#0284c7",
    "badge_current_fg": "#ffffff",
    "badge_external_bg": "rgba(148,163,184,0.35)",
    "badge_external_fg": "#1f2937",
    "solar_dawn": "#b45309",
    "solar_sunrise": "#ea580c",
    "solar_golden_end": "#0ea5e9",
    "solar_noon": "#0284c7",
    "solar_golden_hour": "#e11d48",
    "solar_sunset": "#e11d48",
    "solar_dusk": "#4f46e5",
    "polar_banner": "#0284c7",
    "paused": "#b45309",
    "status_ok": "#16a34a",
    "status_warn": "#d97706",
    "thumb_divider": "rgba(15,23,42,0.47)",
    "thumb_border": "rgba(100,116,139,0.35)",
    "preview_border": "rgba(100,116,139,0.31)",
}

DARK_COLORS: dict[str, str] = {
    "window": "#1e1e1e",
    "window_text": "#e6e6e6",
    "base": "#141414",
    "alternate_base": "#1d1d1d",
    "text": "#e6e6e6",
    "placeholder": "#9ca3af",
    "button": "#2b2b2b",
    "button_text": "#e6e6e6",
    "highlight": "#2f6feb",
    "highlight_text": "#ffffff",
    "menu_bg": "#242424",
    "menu_fg": "#e6e6e6",
    "menu_border": "#3a3a3a",
    "menu_hi": "#2f6feb",
    "menu_hi_fg": "#ffffff",
    "menu_disabled": "#6b7280",
    "tooltip_bg": "#2b2b2b",
    "tooltip_fg": "#e6e6e6",
    "scroll_handle": "#4b5563",
    "segment_sunrise": "#fbbf24",
    "segment_day": "#38bdf8",
    "segment_sunset": "#fb7185",
    "segment_night": "#818cf8",
    "border": "#4b5563",
    "badge_error_bg": "#7f1d1d",
    "badge_error_fg": "#fecaca",
    "badge_current_bg": "#0ea5e9",
    "badge_current_fg": "#0b1220",
    "badge_external_bg": "rgba(148,163,184,0.18)",
    "badge_external_fg": "#cbd5e1",
    "solar_dawn": "#fbbf24",
    "solar_sunrise": "#fb923c",
    "solar_golden_end": "#38bdf8",
    "solar_noon": "#38bdf8",
    "solar_golden_hour": "#fb7185",
    "solar_sunset": "#f43f5e",
    "solar_dusk": "#818cf8",
    "polar_banner": "#7dd3fc",
    "paused": "#fbbf24",
    "status_ok": "#4ade80",
    "status_warn": "#fbbf24",
    "thumb_divider": "rgba(248,250,252,0.63)",
    "thumb_border": "rgba(148,163,184,0.35)",
    "preview_border": "rgba(148,163,184,0.35)",
}


def normalize(value: str | None) -> str:
    return value if value in VALID else AUTO


def current() -> str:
    return _theme


def _system_is_dark() -> bool:
    hints = QGuiApplication.styleHints() if QApplication.instance() else None
    if hints is not None:
        getter = getattr(hints, "colorScheme", None)
        if callable(getter):
            scheme = getter()
            if scheme == Qt.ColorScheme.Dark:
                return True
            if scheme == Qt.ColorScheme.Light:
                return False
            # Unknown（offscreen / 旧 compositor）→ 继续回退

    # freedesktop portal: 1 = prefer dark, 2 = prefer light
    try:
        from PyQt6.QtDBus import QDBusInterface

        iface = QDBusInterface(
            "org.freedesktop.portal.Desktop",
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Settings",
        )
        reply = iface.call("Read", "org.freedesktop.appearance", "color-scheme")
        args = reply.arguments()
        if args:
            variant = getattr(args[0], "variant", lambda: None)()
            value = int(variant)
            if value == 1:
                return True
            if value == 2:
                return False
    except Exception:
        pass
    return False


def system_is_dark() -> bool:
    return _system_is_dark()


def current_is_dark(dark: bool | None = None) -> bool:
    if dark is not None:
        return dark
    return _system_is_dark() if _theme == AUTO else _theme == DARK


def colors(dark: bool | None = None) -> dict[str, str]:
    return DARK_COLORS if current_is_dark(dark) else LIGHT_COLORS


def icon_border_rgba(dark: bool | None = None) -> tuple[int, int, int, int]:
    return (148, 163, 184, 55) if current_is_dark(dark) else (255, 255, 255, 90)


def qcolor(key: str, dark: bool | None = None) -> QColor:
    """把 rgba(...) / #RRGGBB 统一转成 QColor，供 QPainter 使用。"""
    text = colors(dark)[key]
    if text.startswith("rgba("):
        parts = text[5:-1].split(",")
        return QColor(
            int(parts[0]), int(parts[1]), int(parts[2]), int(float(parts[3]) * 255)
        )
    return QColor(text)


def make_palette(dark: bool) -> QPalette:
    palette = QPalette()
    c = colors(dark)
    roles = {
        QPalette.ColorRole.Window: "window",
        QPalette.ColorRole.WindowText: "window_text",
        QPalette.ColorRole.Base: "base",
        QPalette.ColorRole.AlternateBase: "alternate_base",
        QPalette.ColorRole.Text: "text",
        QPalette.ColorRole.Button: "button",
        QPalette.ColorRole.ButtonText: "button_text",
        QPalette.ColorRole.Highlight: "highlight",
        QPalette.ColorRole.HighlightedText: "highlight_text",
        QPalette.ColorRole.ToolTipBase: "tooltip_bg",
        QPalette.ColorRole.ToolTipText: "tooltip_fg",
        QPalette.ColorRole.BrightText: "highlight_text",
        QPalette.ColorRole.Light: "#3a3a3a" if dark else "#ffffff",
        QPalette.ColorRole.Midlight: "#303030" if dark else "#e3e3e3",
        QPalette.ColorRole.Dark: "#141414" if dark else "#9a9a9a",
        QPalette.ColorRole.Mid: "#252525" if dark else "#c0c0c0",
        QPalette.ColorRole.Shadow: "#0a0a0a" if dark else "#555555",
        QPalette.ColorRole.Link: "#7dd3fc" if dark else "#0563c1",
        QPalette.ColorRole.LinkVisited: "#c4b5fd" if dark else "#954f72",
    }
    placeholder = getattr(QPalette.ColorRole, "PlaceholderText", None)
    if placeholder is not None:
        roles[placeholder] = "placeholder"

    for group in (
        QPalette.ColorGroup.Active,
        QPalette.ColorGroup.Inactive,
        QPalette.ColorGroup.Disabled,
    ):
        for role, key in roles.items():
            # 部分角色直接写死色值（如 Light/Shadow），其余按颜色表键查。
            palette.setColor(group, role, QColor(c.get(key, key)))
    return palette


def global_qss(dark: bool) -> str:
    c = colors(dark)
    return f"""
    QMenuBar, QMenu {{
        background: {c['menu_bg']};
        color: {c['menu_fg']};
        border: 1px solid {c['menu_border']};
    }}
    QMenuBar::item {{ padding: 4px 10px; background: transparent; }}
    QMenuBar::item:selected, QMenuBar::item:pressed {{
        background: {c['menu_hi']}; color: {c['menu_hi_fg']};
    }}
    QMenu::item {{ padding: 5px 24px 5px 12px; }}
    QMenu::item:selected {{ background: {c['menu_hi']}; color: {c['menu_hi_fg']}; }}
    QMenu::item:disabled {{ color: {c['menu_disabled']}; background: transparent; }}
    QMenu::separator {{ height: 1px; background: {c['menu_border']}; margin: 4px 4px; }}
    QMenu::indicator:checked {{ background: {c['menu_hi']}; border: 1px solid {c['menu_border']}; }}
    QToolTip {{
        background: {c['tooltip_bg']}; color: {c['tooltip_fg']};
        border: 1px solid {c['menu_border']}; padding: 3px 5px;
    }}
    QScrollBar:horizontal, QScrollBar:vertical {{ background: {c['window']}; }}
    QScrollBar::handle {{ background: {c['scroll_handle']}; border-radius: 4px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ background: transparent; }}
    """


def apply(value: str) -> str:
    """立即应用主题；返回归一化后的值。"""
    global _theme
    _theme = normalize(value)
    app = QApplication.instance()
    if app is not None:
        style = QStyleFactory.create("Fusion")
        if style is not None:
            app.setStyle(style)
        app.setPalette(make_palette(current_is_dark()))
        app.setStyleSheet(global_qss(current_is_dark()))
        changed.emit(_theme)
    return _theme


def connect_system_changes() -> None:
    """仅在跟随系统时监听系统配色变化。"""
    hints = QGuiApplication.styleHints() if QApplication.instance() else None
    if hints is None:
        return
    signal = getattr(hints, "colorSchemeChanged", None)
    if signal is None:
        return

    def on_change(*_args: object) -> None:
        if current() == AUTO:
            apply(AUTO)

    signal.connect(on_change)
