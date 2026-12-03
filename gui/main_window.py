"""ddw-gui 主窗口。

结构：左侧主题库（搜索 + 列表），右侧当前选中主题的预览、太阳时刻条和
24 小时切换时间线。所有会阻塞的操作（ddw info 解压、壁纸应用、systemctl、
缩略图解码）都不在主线程做。
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PyQt6.QtCore import QSettings, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QAction, QKeySequence, QPalette
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from . import backend, imagecache, theme, themeindex
from .backend import DdwCli, ThemeEntry, WorkerTask
from .dialogs import ImportThemeDialog, LoginSetupDialog
from .i18n import locale as i18n_locale
from .i18n import tr
from .settings_dialog import LogDialog, SettingsDialog
from .tray import TrayController
from .widgets import (
    SolarSummaryBar,
    ThemeListItemWidget,
    TimelineStripWidget,
    WallpaperPreviewCanvas,
    create_app_icon,
)

_THUMB_W, _THUMB_H = 96, 54
_SELF_TEST_TIMEOUT_MS = 120_000


class MainWindow(QMainWindow):
    self_test_finished = pyqtSignal(int)

    def __init__(
        self,
        cli: DdwCli,
        allow_tray: bool = True,
        initial_theme: Path | None = None,
    ) -> None:
        super().__init__()
        self._cli = cli
        self._settings = QSettings("ddw", "ddw-gui")
        # 通过 --theme 指定的主题即使不在主题库里也要能被选中（自检/临时预览用）。
        self._extra_theme = initial_theme

        self._entries: list[ThemeEntry] = []
        self._item_widgets: dict[str, ThemeListItemWidget] = {}
        self._pending: dict[WorkerTask, tuple[Callable[[Any], None], Callable[[str], None] | None]] = {}
        self._workers: set[WorkerTask] = set()

        self._selected: ThemeEntry | None = None
        self._active_payload: dict[str, Any] | None = None
        self._service_status: backend.ServiceStatus | None = None
        self._preview_pin: int | None = None
        self._info_token = 0
        self._really_quit = False

        self._self_test: dict[str, Any] | None = None
        self._stall_watch: dict[str, float] | None = None

        self.setWindowTitle(tr("gui.window.title"))
        self.setWindowIcon(create_app_icon())
        self.setMinimumSize(1024, 640)
        self.resize(1180, 780)

        self._build_ui()
        self._build_menus()

        geometry = self._settings.value("geometry")
        if isinstance(geometry, (bytes, bytearray)):
            self.restoreGeometry(geometry)

        self._tray = TrayController(self) if allow_tray else None
        if self._tray is not None and self._tray.is_available():
            self._tray.open_window.connect(self._show_window)
            self._tray.apply_now.connect(self._apply_now)
            self._tray.theme_selected.connect(self._activate_theme_by_path)
            self._tray.paused_toggled.connect(self._set_paused)
            self._tray.service_action.connect(self._service_action)
            self._tray.settings_requested.connect(self._open_settings)
            self._tray.login_setup.connect(self._open_login_setup)
            self._tray.quit_requested.connect(self._quit)
        else:
            self._tray = None
            self._status_note.setText(tr("gui.status.no_tray"))

        theme.changed.connect(self._on_theme_changed)

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(30_000)
        self._refresh_timer.timeout.connect(self._refresh_active_async)
        self._refresh_timer.timeout.connect(self._refresh_service_status_async)
        self._refresh_timer.start()

        self._reload_themes()
        self._refresh_active_async()
        self._refresh_service_status_async()

    # ------------------------------------------------------------------
    # 主题
    # ------------------------------------------------------------------

    def _on_theme_changed(self, _value: str) -> None:
        colors = theme.colors()
        self.setWindowIcon(create_app_icon())
        if self._tray is not None:
            self._tray.rebuild_icons()
        for button in self._timeline._buttons:
            button.refresh_theme()
        self._solar_bar.refresh_theme()
        for widget in self._item_widgets.values():
            widget.refresh_theme()
        self._paused_label.setStyleSheet(
            f"color: {colors['paused']}; font-weight: 600;"
        )
        self._status_note.setStyleSheet(
            f"color: {colors['placeholder']}; font-size: 11px;"
        )
        self._preview.update()

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal)

        splitter.addWidget(self._build_left_panel())
        splitter.addWidget(self._build_right_panel())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([340, 840])
        self.setCentralWidget(splitter)

        self._status_note = QLabel("")
        self._status_note.setStyleSheet(
            f"color: {theme.colors()['placeholder']}; font-size: 11px;"
        )
        self.statusBar().addWidget(self._status_note, 1)

        self._daemon_label = QLabel(tr("gui.status.daemon_checking"))
        self._theme_label = QLabel("")
        self._theme_label.setVisible(False)
        self._service_label = QLabel("")
        self._countdown_label = QLabel("")
        self._paused_label = QLabel("")
        self._paused_label.setStyleSheet(
            f"color: {theme.colors()['paused']}; font-weight: 600;"
        )
        for widget in (
            self._countdown_label,
            self._paused_label,
            self._theme_label,
            self._daemon_label,
            self._service_label,
        ):
            self.statusBar().addPermanentWidget(widget)

    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(300)
        panel.setMaximumWidth(420)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 8, 4, 8)
        layout.setSpacing(6)

        self._search = QLineEdit()
        self._search.setPlaceholderText(tr("gui.search.placeholder"))
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._filter_themes)
        layout.addWidget(self._search)

        self._theme_list = QListWidget()
        self._theme_list.setUniformItemSizes(False)
        self._theme_list.setSpacing(2)
        self._theme_list.currentItemChanged.connect(self._on_current_changed)
        self._theme_list.itemDoubleClicked.connect(self._on_item_activated)
        layout.addWidget(self._theme_list, 1)

        buttons = QHBoxLayout()
        import_btn = QPushButton(tr("gui.action.import"))
        import_btn.clicked.connect(self._import_theme)
        remove_btn = QPushButton(tr("gui.action.remove"))
        remove_btn.clicked.connect(self._remove_selected_theme)
        buttons.addWidget(import_btn)
        buttons.addWidget(remove_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return panel

    def _build_right_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(4, 8, 8, 8)
        layout.setSpacing(8)

        self._solar_bar = SolarSummaryBar()
        layout.addWidget(self._solar_bar)

        self._preview = WallpaperPreviewCanvas()
        layout.addWidget(self._preview, 1)

        info_row = QHBoxLayout()
        self._info_label = QLabel(tr("gui.info.select_theme"))
        self._info_label.setStyleSheet("font-weight: 600;")
        info_row.addWidget(self._info_label, 1)

        self._apply_btn = QPushButton(tr("gui.action.apply_now"))
        self._apply_btn.clicked.connect(self._apply_now)
        info_row.addWidget(self._apply_btn)

        self._set_btn = QPushButton(tr("gui.action.set_wallpaper"))
        self._set_btn.setDefault(True)
        self._set_btn.clicked.connect(self._activate_selected)
        info_row.addWidget(self._set_btn)
        layout.addLayout(info_row)

        hint = QLabel(tr("gui.hint.timeline_preview"))
        hint.setStyleSheet(f"color: {theme.colors()['placeholder']}; font-size: 11px;")
        layout.addWidget(hint)

        self._timeline = TimelineStripWidget()
        self._timeline.slice_selected.connect(self._on_slice_clicked)
        layout.addWidget(self._timeline)
        return panel

    def _build_menus(self) -> None:
        menubar = self.menuBar()

        file_menu = menubar.addMenu(tr("gui.menu.file"))
        self._add_action(file_menu, tr("gui.action.import"), QKeySequence.StandardKey.Open, self._import_theme)
        self._add_action(file_menu, tr("gui.action.rescan"), QKeySequence("F5"), self._reload_themes)
        file_menu.addSeparator()
        self._add_action(file_menu, tr("gui.action.quit"), QKeySequence.StandardKey.Quit, self._quit)

        theme_menu = menubar.addMenu(tr("gui.menu.theme"))
        self._add_action(
            theme_menu, tr("gui.action.set_wallpaper"), QKeySequence("Return"), self._activate_selected
        )
        self._add_action(
            theme_menu, tr("gui.action.apply_now"), QKeySequence("Ctrl+Return"), self._apply_now
        )
        self._add_action(theme_menu, tr("gui.action.reveal"), None, self._reveal_selected)
        self._add_action(theme_menu, tr("gui.action.reload_preview"), None, self._reload_selected_preview)
        theme_menu.addSeparator()
        self._add_action(theme_menu, tr("gui.action.remove_from_library"), None, self._remove_selected_theme)

        service_menu = menubar.addMenu(tr("gui.menu.service"))
        self._add_action(service_menu, tr("gui.action.install_enable"), None, lambda: self._service_install())
        self._add_action(service_menu, tr("gui.action.start"), None, lambda: self._service_action("start"))
        self._add_action(service_menu, tr("gui.action.restart"), None, lambda: self._service_action("restart"))
        self._add_action(service_menu, tr("gui.action.stop"), None, lambda: self._service_action("stop"))
        service_menu.addSeparator()
        self._add_action(service_menu, tr("gui.action.view_logs"), None, self._show_logs)
        self._add_action(service_menu, tr("gui.action.login_setup"), None, self._open_login_setup)
        self._add_action(service_menu, tr("gui.action.settings"), QKeySequence("Ctrl+,"), self._open_settings)

        help_menu = menubar.addMenu(tr("gui.menu.help"))
        self._add_action(help_menu, tr("gui.action.about"), None, self._show_about)

    def _add_action(self, menu, text: str, shortcut, slot) -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(shortcut)
        action.triggered.connect(lambda *_: slot())
        menu.addAction(action)
        return action

    # ------------------------------------------------------------------
    # 主题列表
    # ------------------------------------------------------------------

    def _reload_themes(self) -> None:
        active_path = None
        if self._active_payload:
            active_path = self._active_payload.get("source_path")
        else:
            cfg = backend.load_config()
            active_path = cfg.theme_path

        entries = backend.discover_themes(active_path)

        if self._extra_theme is not None:
            try:
                resolved = self._extra_theme.expanduser().resolve()
            except OSError:
                resolved = self._extra_theme
            if resolved.exists() and not any(e.path.resolve() == resolved for e in entries):
                entries.insert(
                    0,
                    backend.ThemeEntry(
                        name=resolved.stem if resolved.is_file() else resolved.name,
                        path=resolved,
                        in_library=False,
                    ),
                )

        themeindex.prune({str(entry.path.resolve()) for entry in entries})

        # 用索引里的缓存信息预填，避免启动时对每个主题都跑 ddw info。
        for entry in entries:
            payload = themeindex.get(entry.path)
            if payload:
                self._apply_payload_to_entry(entry, payload)

        self._entries = entries
        self._theme_list.clear()
        self._item_widgets.clear()

        for index, entry in enumerate(entries):
            item = QListWidgetItem(self._theme_list)
            item.setData(Qt.ItemDataRole.UserRole, index)
            widget = ThemeListItemWidget(entry)
            item.setSizeHint(widget.sizeHint())
            self._theme_list.addItem(item)
            self._theme_list.setItemWidget(item, widget)
            self._item_widgets[str(entry.path)] = widget

        if self._tray is not None:
            self._tray.rebuild_theme_menu(entries)

        self._select_active_entry()
        self._filter_themes(self._search.text())

    def _select_active_entry(self) -> None:
        target = None
        for index, entry in enumerate(self._entries):
            if entry.is_active:
                target = index
                break
        if target is None and self._entries:
            target = 0
        if target is not None:
            self._theme_list.setCurrentRow(target)

    def _filter_themes(self, text: str) -> None:
        needle = text.strip().lower()
        for row in range(self._theme_list.count()):
            item = self._theme_list.item(row)
            index = item.data(Qt.ItemDataRole.UserRole)
            entry = self._entries[index]
            haystack = f"{entry.label} {entry.name}".lower()
            item.setHidden(bool(needle) and needle not in haystack)

    def _current_entry(self) -> ThemeEntry | None:
        item = self._theme_list.currentItem()
        if item is None:
            return None
        index = item.data(Qt.ItemDataRole.UserRole)
        if index is None or not (0 <= index < len(self._entries)):
            return None
        return self._entries[index]

    def _on_current_changed(self, current: QListWidgetItem | None, _previous) -> None:
        if current is None:
            return
        # 快速连点列表时只在停下来之后才真正发一次 ddw info。
        self._info_token += 1
        QTimer.singleShot(160, self._on_selection_settled)

    def _on_item_activated(self, _item: QListWidgetItem) -> None:
        self._activate_selected()

    def _on_selection_settled(self) -> None:
        entry = self._current_entry()
        if entry is None or entry is self._selected:
            return
        self._selected = entry
        self._preview_pin = None
        token = self._info_token

        cached = themeindex.get(entry.path)
        if cached is not None:
            self._apply_info(entry, cached, token)
            return

        self._info_label.setText(tr("gui.status.reading", label=entry.label))
        path = entry.path
        self._run(
            lambda: self._cli.info(path),
            lambda payload: self._apply_info(entry, payload, token),
            lambda message: self._on_info_failed(entry, message, token),
        )

    def _apply_payload_to_entry(self, entry: ThemeEntry, payload: dict[str, Any]) -> None:
        entry.info_payload = payload
        entry.display_name = payload.get("display_name") or entry.name
        entry.four_segments = bool(payload.get("four_segments"))
        entry.credits = payload.get("image_credits")
        entry.day_highlight_path = _as_path(payload.get("day_highlight_path"))
        entry.night_highlight_path = _as_path(payload.get("night_highlight_path"))

    def _apply_info(self, entry: ThemeEntry, payload: dict[str, Any], token: int) -> None:
        if token != self._info_token:
            return  # 用户已经切到别的主题，丢弃过期结果

        self._apply_payload_to_entry(entry, payload)
        themeindex.put(entry.path, payload)

        widget = self._item_widgets.get(str(entry.path))
        if widget is not None:
            widget.update_entry(entry)
            item = self._theme_list.currentItem()
            if item is not None:
                item.setSizeHint(widget.sizeHint())

        self._solar_bar.update_solar(payload.get("solar"))
        timeline = payload.get("timeline") or []
        current_index = self._timeline.set_timeline(timeline)
        self._decode_timeline_thumbnails()
        self._decode_split_thumbnails(entry)

        if self._preview_pin is None:
            current = payload.get("current") or {}
            self._preview.set_preview(
                _as_path(current.get("image_path")),
                current.get("segment"),
                _caption(entry, current),
            )
        self._update_info_label(entry, payload)

        if self._self_test and self._self_test.get("target") == str(entry.path):
            self._self_test["info_at"] = time.monotonic()
            QTimer.singleShot(1200, self._finish_self_test)

        if self._tray is not None:
            self._tray.rebuild_theme_menu(self._entries)

        self._timeline.select_index(current_index, emit=False)

    def _on_info_failed(self, entry: ThemeEntry, message: str, token: int) -> None:
        if token != self._info_token:
            return
        entry.error = message.splitlines()[0] if message else tr("gui.error.parse_failed")
        widget = self._item_widgets.get(str(entry.path))
        if widget is not None:
            widget.update_entry(entry)
        self._info_label.setText(tr("gui.info.unparsable", label=entry.label))
        self._preview.set_preview(None, None, "")
        self._solar_bar.update_solar(None)
        self._timeline.set_timeline([])

    def _update_info_label(self, entry: ThemeEntry, payload: dict[str, Any]) -> None:
        current = payload.get("current") or {}
        segment = str(current.get("segment", ""))
        from .widgets import segment_label

        seg_label = segment_label(segment)
        index = int(current.get("slice_index", 0)) + 1
        count = int(current.get("slice_count", 0))
        filename = current.get("image_filename", "")
        self._info_label.setText(
            tr(
                "gui.info.line",
                label=entry.label,
                segment=seg_label,
                index=index,
                count=count,
                file=filename,
            )
        )

    def _decode_timeline_thumbnails(self) -> None:
        jobs = self._timeline.thumbnail_jobs(_THUMB_W, _THUMB_H)
        if not jobs:
            return

        def work() -> list[tuple[int, Path, Any]]:
            results: list[tuple[int, Path, Any]] = []
            for index, path, width, height in jobs:
                image = imagecache.load_image(path, width, height)
                if image is not None:
                    results.append((index, path, image))
            return results

        self._run(work, self._apply_timeline_thumbnails)

    def _apply_timeline_thumbnails(self, results: list[tuple[int, Path, Any]]) -> None:
        for index, path, image in results:
            pixmap = _pixmap_from_image(image)
            if pixmap is None:
                continue
            imagecache.remember(path, _THUMB_W, _THUMB_H, pixmap)
            self._timeline.apply_thumbnail(index, pixmap)

    def _decode_split_thumbnails(self, entry: ThemeEntry) -> None:
        """列表项那张对角日夜拼图也要异步解码，否则每次切主题都卡 ~200ms。"""
        day = entry.day_highlight_path
        night = entry.night_highlight_path
        if day is None and night is None:
            return

        def work() -> tuple[Any, Any]:
            return (
                imagecache.load_image(day, _THUMB_W, _THUMB_H) if day else None,
                imagecache.load_image(night, _THUMB_W, _THUMB_H) if night else None,
            )

        def done(result: tuple[Any, Any]) -> None:
            day_image, night_image = result
            day_pm = _pixmap_from_image(day_image)
            night_pm = _pixmap_from_image(night_image)
            if day_pm is not None and day is not None:
                imagecache.remember(day, _THUMB_W, _THUMB_H, day_pm)
            if night_pm is not None and night is not None:
                imagecache.remember(night, _THUMB_W, _THUMB_H, night_pm)
            widget = self._item_widgets.get(str(entry.path))
            if widget is not None:
                widget.set_split_images(day_pm, night_pm)

        self._run(work, done, lambda _message: None)

    def _on_slice_clicked(self, index: int) -> None:
        # 只更新预览，不碰桌面。
        entry = self._selected
        if entry is None or entry.info_payload is None:
            return
        timeline = entry.info_payload.get("timeline") or []
        if not (0 <= index < len(timeline)):
            return
        self._preview_pin = index
        slice_info = timeline[index]
        self._preview.set_preview(
            _as_path(slice_info.get("image_path")),
            slice_info.get("segment"),
            _caption(entry, slice_info),
        )

    def _reload_selected_preview(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        themeindex.prune({str(e.path.resolve()) for e in self._entries})
        self._selected = None
        self._on_selection_settled()

    # ------------------------------------------------------------------
    # 动作
    # ------------------------------------------------------------------

    def _activate_selected(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        self._set_active(entry)

    def _activate_theme_by_path(self, raw_path: str) -> None:
        for entry in self._entries:
            if str(entry.path) == raw_path:
                self._set_active(entry)
                return

    def _set_active(self, entry: ThemeEntry) -> None:
        if entry.error:
            QMessageBox.warning(self, tr("gui.error.cannot_set"), entry.error)
            return

        self._status_note.setText(tr("gui.status.applying", label=entry.label))
        path = entry.path
        self._run(
            lambda: self._cli.set_theme(path),
            lambda message: self._on_active_changed(entry, message),
            self._show_error,
        )

    def _on_active_changed(self, entry: ThemeEntry, message: object) -> None:
        for item in self._entries:
            item.is_active = item.path == entry.path
        self._status_note.setText(tr("gui.status.applied", label=entry.label))
        self._refresh_active_async()
        if self._tray is not None:
            self._tray.rebuild_theme_menu(self._entries)
        widget_map = self._item_widgets
        for candidate in self._entries:
            widget = widget_map.get(str(candidate.path))
            if widget is not None:
                widget.update_entry(candidate)

    def _apply_now(self) -> None:
        self._status_note.setText(tr("gui.status.applying_now"))
        self._run(
            lambda: self._cli.apply(),
            lambda message: self._on_applied(message),
            self._show_error,
        )

    def _on_applied(self, message: object) -> None:
        self._status_note.setText(tr("gui.status.applied_now"))
        self._refresh_active_async()

    def _refresh_active_async(self) -> None:
        active_entry = next((e for e in self._entries if e.is_active), None)
        path = active_entry.path if active_entry is not None else None
        if path is None:
            cfg = backend.load_config()
            path = Path(cfg.theme_path) if cfg.theme_path else None
        # 「未配置主题」有自己的格子，绝不能占用守护进程格（否则 30s 定时器会反复覆盖状态）。
        self._theme_label.setText(tr("gui.status.no_theme") if path is None else "")
        self._theme_label.setVisible(path is None)
        if path is None:
            return

        def work() -> dict[str, Any]:
            return self._cli.info(path)

        self._run(work, self._on_active_info, lambda _message: None)

    def _on_active_info(self, payload: dict[str, Any]) -> None:
        self._active_payload = payload
        current = payload.get("current") or {}
        label = payload.get("display_name") or payload.get("theme_name") or ""
        if self._tray is not None:
            self._tray.set_active(
                str(label),
                current.get("segment"),
                f'{int(current.get("slice_index", 0)) + 1}/{int(current.get("slice_count", 0))}',
                _short_time(current.get("next_update")),
            )
        self._paused_label.setText(tr("gui.status.paused") if payload.get("paused") else "")
        if self._tray is not None:
            self._tray.set_paused(bool(payload.get("paused")))
        self._tick()

    def _set_paused(self, paused: bool) -> None:
        def work() -> str:
            backend.set_paused(paused)
            try:
                return self._cli.reload_daemon()
            except backend.DdwCliError:
                return ""

        def done(_message: object) -> None:
            self._paused_label.setText(tr("gui.status.paused") if paused else "")
            self._status_note.setText(
                tr("gui.status.paused") if paused else tr("gui.status.resumed")
            )
            if self._tray is not None:
                self._tray.set_paused(paused)
            # 用缓存的快照判断，别在 GUI 线程里再跑一次 systemctl（最坏卡 10s）。
            if paused and (self._service_status is None or not self._service_status.running):
                self._status_note.setText(tr("gui.status.paused_no_daemon"))
            self._refresh_service_status_async()

        self._run(work, done, self._show_error)

    def _import_theme(self) -> None:
        dialog = ImportThemeDialog(self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return

        source = dialog.selected_path
        copy_to_library = dialog.copy_to_library
        apply_immediately = dialog.apply_immediately

        def work() -> tuple[Path, str]:
            dest = backend.import_theme_to_library(source, copy_to_library)
            if apply_immediately:
                return dest, self._cli.set_theme(dest)
            return dest, ""

        def done(result: tuple[Path, str]) -> None:
            dest, message = result
            self._status_note.setText(tr("gui.status.imported", name=dest.name))
            self._reload_themes()
            for index, entry in enumerate(self._entries):
                if entry.path == dest or entry.path.resolve() == dest:
                    self._theme_list.setCurrentRow(index)
                    break
            if message:
                self._refresh_active_async()

        self._run(work, done, self._show_error)

    def _remove_selected_theme(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        if not entry.in_library:
            QMessageBox.information(
                self,
                tr("gui.remove.not_in_library_title"),
                tr("gui.remove.not_in_library_body"),
            )
            return

        confirm = QMessageBox.question(
            self,
            tr("gui.remove.title"),
            tr("gui.remove.confirm", label=entry.label, path=entry.path),
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        try:
            backend.remove_library_theme(entry.path)
        except (PermissionError, OSError) as exc:
            QMessageBox.critical(self, tr("gui.remove.failed_title"), str(exc))
            return

        imagecache.clear()
        self._status_note.setText(tr("gui.status.removed", label=entry.label))
        self._reload_themes()

    def _reveal_selected(self) -> None:
        entry = self._current_entry()
        if entry is not None:
            backend.reveal_in_file_manager(entry.path)

    def _refresh_service_status_async(self) -> None:
        self._run(
            backend.query_service_status,
            self._on_service_status,
            self._on_service_error,
        )

    def _on_service_status(self, status: backend.ServiceStatus) -> None:
        self._service_status = status
        self._daemon_label.setText(backend.format_daemon_state(status, "bar"))
        if status.installed:
            self._service_label.setText(
                tr(
                    "gui.status.service",
                    active=backend.localize_service_state(status.active_state),
                    enabled=backend.localize_service_state(status.enabled_state),
                )
            )
        else:
            self._service_label.setText("")
        if self._tray is not None:
            self._tray.set_daemon_state(backend.format_daemon_state(status, "tray"))
            if self._active_payload:
                self._tray.set_paused(bool(self._active_payload.get("paused")))

    def _on_service_error(self, _message: str) -> None:
        self._service_status = None
        self._daemon_label.setText(tr("gui.status.daemon_unknown"))
        self._service_label.setText("")
        if self._tray is not None:
            self._tray.set_daemon_state(tr("gui.status.daemon_unknown"))

    def _service_install(self) -> None:
        self._run(
            lambda: self._cli.service_install(enable=True),
            lambda message: self._after_service(str(message)),
            self._show_error,
        )

    def _service_action(self, action: str) -> None:
        if action == "install":
            self._service_install()
            return
        if action == "logs":
            self._show_logs()
            return
        self._run(
            lambda: backend.control_user_service(action),
            lambda message: self._after_service(str(message)),
            self._show_error,
        )

    def _after_service(self, message: str) -> None:
        self._status_note.setText(tr("gui.status.service_done"))
        self._refresh_service_status_async()

    def _show_logs(self) -> None:
        LogDialog(self).exec()

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self._cli, self)
        dialog.config_saved.connect(self._on_config_saved)
        dialog.service_changed.connect(self._refresh_service_status_async)
        dialog.exec()
        # 对话框里可能点了启动/停止/自启，关掉后无条件对齐一次状态栏。
        self._refresh_service_status_async()

    def _on_config_saved(self) -> None:
        self._status_note.setText(tr("gui.status.settings_saved"))
        self._reload_themes()
        self._refresh_active_async()

    def _open_login_setup(self) -> None:
        cfg = backend.load_config()
        LoginSetupDialog(self._cli, cfg.login_wallpaper_path, self).exec()

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            tr("gui.about.title"),
            tr("gui.about.body"),
        )

    # ------------------------------------------------------------------
    # 定时器 / 状态
    # ------------------------------------------------------------------

    def _tick(self) -> None:
        payload = self._active_payload
        if not payload:
            self._countdown_label.setText("")
            return
        current = payload.get("current") or {}
        next_update = current.get("next_update")
        if not next_update:
            return
        try:
            target = datetime.fromisoformat(str(next_update))
        except ValueError:
            return
        now = datetime.now(target.tzinfo) if target.tzinfo else datetime.now()
        remain = int((target - now).total_seconds())
        if remain <= 0:
            self._countdown_label.setText(tr("gui.status.switching"))
            return
        hours, rest = divmod(remain, 3600)
        minutes, _seconds = divmod(rest, 60)
        self._countdown_label.setText(
            tr(
                "gui.status.countdown",
                time=target.strftime("%H:%M"),
                remain=f"{hours:02d}:{minutes:02d}",
            )
        )

    # ------------------------------------------------------------------
    # 线程
    # ------------------------------------------------------------------

    def _run(
        self,
        fn: Callable[[], Any],
        on_ok: Callable[[Any], None],
        on_err: Callable[[str], None] | None = None,
    ) -> None:
        worker = WorkerTask(fn, self)
        self._pending[worker] = (on_ok, on_err)
        self._workers.add(worker)
        worker.finished_ok.connect(self._task_ok)
        worker.failed.connect(self._task_failed)
        # 不能用自定义信号触发 deleteLater：finished_ok 是在 run() 内部发出的，
        # 此时线程尚未真正结束，销毁 QThread 会让 Qt 直接 abort。
        # 内置的 finished 信号在 run() 返回之后才发，才是安全的删除时机。
        worker.finished.connect(worker.deleteLater)
        worker.start()

    @pyqtSlot(object)
    def _task_ok(self, result: object) -> None:
        self._finish_task(self.sender(), result, None)

    @pyqtSlot(str)
    def _task_failed(self, message: str) -> None:
        self._finish_task(self.sender(), None, message)

    def _finish_task(self, worker: object, result: Any, error: str | None) -> None:
        callbacks = self._pending.pop(worker, None)
        self._workers.discard(worker)
        # 删除交给 worker.finished -> deleteLater，见 _run 里的说明。
        if callbacks is None:
            return
        on_ok, on_err = callbacks
        try:
            if error is None:
                on_ok(result)
            elif on_err is not None:
                on_err(error)
            else:
                self._show_error(error)
        except Exception:  # noqa: BLE001 - 回调里的异常不能静默吞掉也不能崩掉事件循环
            import traceback

            traceback.print_exc()

    def _show_error(self, message: str) -> None:
        text = message.strip() or tr("gui.error.unknown")
        self._status_note.setText(text.splitlines()[0])
        QMessageBox.warning(self, tr("gui.error.title"), text)

    # ------------------------------------------------------------------
    # 窗口生命周期
    # ------------------------------------------------------------------

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit(self) -> None:
        self._really_quit = True
        self._shutdown()
        QApplication.quit()

    def _shutdown(self) -> None:
        self._tick_timer.stop()
        self._refresh_timer.stop()
        if getattr(self, "_stall_timer", None) is not None:
            self._stall_timer.stop()
        self._settings.setValue("geometry", self.saveGeometry())

        # 关键：窗口销毁时若还有 QThread 在跑，Qt 会直接 fatal abort。
        # 所以退出前必须等所有工作线程结束；实在等不到就硬退，绕开析构。
        stuck = False
        for worker in list(self._workers):
            try:
                if not worker.wait(10_000):
                    stuck = True
            except RuntimeError:
                # 已被 deleteLater 回收，Python 包装失效，跳过
                pass
        self._workers.clear()
        self._pending.clear()

        if self._tray is not None:
            self._tray.shutdown()

        if stuck:
            import os
            import sys

            sys.stderr.write(tr("gui.error.shutdown_timeout") + "\n")
            sys.stderr.flush()
            sys.stdout.flush()
            os._exit(0)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._tray is not None and not self._really_quit:
            event.ignore()
            self.hide()
            already_hinted = self._settings.value("hinted_tray", False, type=bool)
            if not already_hinted:
                self._settings.setValue("hinted_tray", True)
                self._tray.notify(
                    tr("gui.tray.notify_title"),
                    tr("gui.tray.notify_body"),
                )
            return
        self._shutdown()
        event.accept()

    # ------------------------------------------------------------------
    # 自检（--self-test）
    # ------------------------------------------------------------------

    def start_self_test(self, theme_path: Path | None) -> None:
        self._self_test = {
            "target": str(theme_path.resolve()) if theme_path else None,
            "started": time.monotonic(),
            "info_at": None,
        }
        self._install_stall_watch()
        QTimer.singleShot(0, self._self_test_pick)
        QTimer.singleShot(_SELF_TEST_TIMEOUT_MS, self._self_test_timeout)

    def _install_stall_watch(self) -> None:
        # 每 100ms 打点，用来量化主线程最长停顿——这是"看起来完成、实际卡死"的量化指标。
        self._stall_watch = {"last": time.monotonic(), "max": 0.0}
        timer = QTimer(self)
        timer.setInterval(100)

        def probe() -> None:
            assert self._stall_watch is not None
            now = time.monotonic()
            gap = now - self._stall_watch["last"]
            self._stall_watch["last"] = now
            self._stall_watch["max"] = max(self._stall_watch["max"], gap)

        timer.timeout.connect(probe)
        timer.start()
        self._stall_timer = timer

    def _self_test_pick(self) -> None:
        assert self._self_test is not None
        target = self._self_test["target"]
        wanted = None
        if target:
            for index, entry in enumerate(self._entries):
                if str(entry.path.resolve()) == target:
                    wanted = index
                    break
        if wanted is None:
            wanted = 0
        if not self._entries:
            print("SELFTEST FAIL no-themes")
            self.self_test_finished.emit(1)
            return
        entry = self._entries[wanted]
        if self._self_test["target"] is None:
            self._self_test["target"] = str(entry.path.resolve())
        self._theme_list.setCurrentRow(wanted)
        # 跳过防抖，立刻加载
        self._info_token += 1
        self._on_selection_settled()

    def _finish_self_test(self) -> None:
        assert self._self_test is not None
        pixmap = getattr(self._preview, "_pixmap", None)
        slices = self._timeline.count()
        tray_available = 1 if (self._tray is not None and self._tray.is_available()) else 0
        stall = 0.0
        if self._stall_watch is not None:
            stall = self._stall_watch["max"] * 1000

        ok = pixmap is not None and slices >= 14
        status = "OK" if ok else "FAIL"
        icon_sizes = len(create_app_icon().availableSizes())
        print(
            f"SELFTEST {status} preview={1 if pixmap is not None else 0} "
            f"timeline={slices} tray={tray_available} "
            f"icon_sizes={icon_sizes} stall_ms={stall:.0f} i18n={i18n_locale()} "
            f"theme={theme.current() or 'auto'} dark={1 if theme.current_is_dark() else 0} "
            f"palette_window={QApplication.palette().color(QPalette.ColorRole.Window).name()} "
            f"style={QApplication.instance().style().metaObject().className()}"
        )
        if stall > 800:
            print(f"SELFTEST WARN main-thread stall {stall:.0f} ms exceeds 800 ms")
        self.self_test_finished.emit(0 if ok else 1)

    def _self_test_timeout(self) -> None:
        if self._self_test is None:
            return
        if self._self_test.get("info_at") is None:
            print("SELFTEST FAIL timeout")
            self.self_test_finished.emit(1)


def _as_path(value: Any) -> Path | None:
    return Path(value) if value else None


def _caption(entry: ThemeEntry, slice_info: dict[str, Any]) -> str:
    filename = slice_info.get("image_filename") or ""
    index = int(slice_info.get("slice_index", 0)) + 1
    count = int(slice_info.get("slice_count", 0))
    if count:
        return f"{entry.label} · {index}/{count} · {filename}"
    return f"{entry.label} · {filename}"


def _short_time(value: Any) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).strftime("%H:%M")
    except ValueError:
        return None


def _pixmap_from_image(image: Any):
    from PyQt6.QtGui import QPixmap

    if image is None:
        return None
    pixmap = QPixmap.fromImage(image)
    return None if pixmap.isNull() else pixmap
