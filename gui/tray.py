"""系统托盘：显示当前时段、快速切主题、暂停/恢复、控制服务。

设计要点：
- 托盘不可用时（例如部分 Wayland 环境、offscreen 冒烟测试）不创建图标，
  由主窗口提示"关闭窗口将退出"，绝不让程序变成一个没有界面的幽灵进程。
- 图标按时段换色环、暂停时压暗加斜杠，这样不看 tooltip 也知道当前状态。
"""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QIcon
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

from .backend import ThemeEntry
from .i18n import tr
from .widgets import SEGMENT_COLORS, create_app_icon, segment_label

_SEGMENT_ICON_KEY = {key: key for key in SEGMENT_COLORS}


class TrayController(QObject):
    open_window = pyqtSignal()
    apply_now = pyqtSignal()
    theme_selected = pyqtSignal(str)
    paused_toggled = pyqtSignal(bool)
    service_action = pyqtSignal(str)
    settings_requested = pyqtSignal()
    login_setup = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._available = QSystemTrayIcon.isSystemTrayAvailable()
        self._tray: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        self._status_action: QAction | None = None
        self._daemon_action: QAction | None = None
        self._theme_menu: QMenu | None = None
        self._pause_action: QAction | None = None
        self._daemon_text = ""
        self._active_theme_label = ""
        self._active_segment: str | None = None
        self._active_next_time: str | None = None
        self._icons = self._build_icons()
        if self._available:
            self._build()

    # ---- 生命周期 ----

    def is_available(self) -> bool:
        return self._available

    def rebuild_icons(self) -> None:
        """主题变化后重绘图标（边框色随深浅主题变化）。"""
        self._icons = self._build_icons()
        if self._tray is not None:
            paused = self._pause_action is not None and self._pause_action.isChecked()
            self._tray.setIcon(self._icons["paused" if paused else "default"])

    def _build_icons(self) -> dict[str, QIcon]:
        # tray=True：托盘只用到 16–48，没必要为每个变体渲染 9 个尺寸
        icons = {"default": create_app_icon(tray=True)}
        for segment in _SEGMENT_ICON_KEY:
            icons[segment] = create_app_icon(segment, tray=True)
        icons["paused"] = create_app_icon(None, dimmed=True, tray=True)
        return icons

    def _build(self) -> None:
        tray = QSystemTrayIcon(self._icons["default"], self)
        tray.setToolTip(tr("gui.window.title"))
        menu = QMenu()

        self._status_action = menu.addAction(tr("gui.tray.no_theme"))
        self._status_action.setEnabled(False)
        self._daemon_action = menu.addAction(tr("gui.status.daemon_checking"))
        self._daemon_action.setEnabled(False)
        menu.addSeparator()

        open_act = menu.addAction(tr("gui.tray.open_window"))
        open_act.triggered.connect(lambda *_: self.open_window.emit())
        apply_act = menu.addAction(tr("gui.action.apply_now"))
        apply_act.triggered.connect(lambda *_: self.apply_now.emit())

        self._theme_menu = menu.addMenu(tr("gui.tray.switch_theme"))
        self._theme_menu.setEnabled(False)

        menu.addSeparator()
        self._pause_action = menu.addAction(tr("gui.tray.pause"))
        self._pause_action.setCheckable(True)
        self._pause_action.toggled.connect(self._on_pause_toggled)

        service_menu = menu.addMenu(tr("gui.tray.service"))
        for label_key, action in (
            ("gui.action.start", "start"),
            ("gui.action.restart", "restart"),
            ("gui.action.stop", "stop"),
        ):
            item = service_menu.addAction(tr(label_key))
            item.triggered.connect(lambda *_, act=action: self.service_action.emit(act))
        service_menu.addSeparator()
        logs_act = service_menu.addAction(tr("gui.action.view_logs"))
        logs_act.triggered.connect(lambda *_: self.service_action.emit("logs"))

        settings_act = menu.addAction(tr("gui.action.settings"))
        settings_act.triggered.connect(lambda *_: self.settings_requested.emit())

        menu.addSeparator()
        login_act = menu.addAction(tr("gui.action.login_setup"))
        login_act.triggered.connect(lambda *_: self.login_setup.emit())
        quit_act = menu.addAction(tr("gui.action.quit"))
        quit_act.triggered.connect(lambda *_: self.quit_requested.emit())

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_activated)
        tray.show()

        self._tray = tray
        self._menu = menu

    def shutdown(self) -> None:
        if self._tray is not None:
            self._tray.hide()
            self._tray = None

    # ---- 状态更新 ----

    def set_active(
        self,
        theme_label: str,
        segment: str | None = None,
        detail: str = "",
        next_time: str | None = None,
    ) -> None:
        if self._tray is None:
            return
        seg_label = segment_label(segment)
        text = tr("gui.tray.status", segment=seg_label, theme=theme_label) if seg_label else theme_label
        if detail:
            text = f"{text}  {detail}"
        if self._status_action is not None:
            self._status_action.setText(text)

        self._active_theme_label = theme_label
        self._active_segment = segment
        self._active_next_time = next_time
        self._refresh_tooltip()
        if self._pause_action is None or not self._pause_action.isChecked():
            self._tray.setIcon(self._icons.get(segment or "", self._icons["default"]))

    def set_daemon_state(self, text: str) -> None:
        """托盘也显示守护进程状态，与状态栏/设置页同一口径。"""
        self._daemon_text = text
        if self._daemon_action is not None:
            self._daemon_action.setText(text)
        self._refresh_tooltip()

    def _refresh_tooltip(self) -> None:
        if self._tray is None:
            return
        if self._active_theme_label:
            tip = tr("gui.tray.tooltip", theme=self._active_theme_label)
        else:
            tip = tr("gui.window.title")
        seg_label = segment_label(self._active_segment)
        if seg_label:
            tip = tr("gui.tray.tooltip_segment", tip=tip, segment=seg_label)
        if self._active_next_time:
            tip = tr("gui.tray.tooltip_next", tip=tip, time=self._active_next_time)
        if self._daemon_text:
            tip = tr("gui.tray.tooltip_daemon", tip=tip, daemon=self._daemon_text)
        self._tray.setToolTip(tip)

    def set_paused(self, paused: bool) -> None:
        if self._pause_action is not None:
            self._pause_action.blockSignals(True)
            self._pause_action.setChecked(paused)
            self._pause_action.blockSignals(False)
        if self._tray is not None:
            self._tray.setIcon(self._icons["paused"] if paused else self._icons["default"])

    def rebuild_theme_menu(self, entries: list[ThemeEntry]) -> None:
        if self._theme_menu is None:
            return
        self._theme_menu.clear()
        self._theme_menu.setEnabled(bool(entries))
        if not entries:
            return

        group = QActionGroup(self._theme_menu)
        group.setExclusive(True)
        for entry in entries:
            action = self._theme_menu.addAction(entry.label)
            action.setCheckable(True)
            action.setChecked(entry.is_active)
            if entry.error:
                action.setEnabled(False)
                action.setText(tr("gui.info.unparsable", label=entry.label))
            group.addAction(action)
            action.triggered.connect(
                lambda *_, path=str(entry.path): self.theme_selected.emit(path)
            )

    def notify(self, title: str, message: str) -> None:
        if self._tray is not None:
            self._tray.showMessage(title, message, self._icons["default"], 5000)

    # ---- 内部 ----

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_window.emit()

    def _on_pause_toggled(self, checked: bool) -> None:
        self.paused_toggled.emit(checked)
