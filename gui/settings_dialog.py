"""设置对话框：调度方式、壁纸目标、systemd 服务。"""

from __future__ import annotations

from PyQt6.QtCore import QTime, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from . import backend
from .backend import (
    CITY_PRESETS,
    FILL_MODE_OPTIONS,
    DdwCli,
    DdwCliError,
    WorkerTask,
    is_login_sync_initialized,
)
from . import theme
from .i18n import tr

THEME_OPTIONS: list[tuple[str, str]] = [
    ("", "gui.settings.theme.follow_system"),
    ("dark", "gui.settings.theme.dark"),
    ("light", "gui.settings.theme.light"),
]
LANGUAGE_OPTIONS: list[tuple[str, str]] = [
    ("", "gui.settings.language.follow_system"),
    ("en", "gui.settings.language.en"),
    ("zh-CN", "gui.settings.language.zh_cn"),
]


class SettingsDialog(QDialog):
    config_saved = pyqtSignal()
    service_changed = pyqtSignal()

    def __init__(self, cli: DdwCli, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cli = cli
        self._pending: dict[WorkerTask, tuple] = {}
        self._workers: set[WorkerTask] = set()
        self._autostart_busy = False
        self.setWindowTitle(tr("gui.settings.title"))
        self.setMinimumWidth(620)

        self._cfg = backend.load_config()

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(self._build_appearance_tab(), tr("gui.settings.tab.appearance"))
        tabs.addTab(self._build_schedule_tab(), tr("gui.settings.tab.schedule"))
        tabs.addTab(self._build_wallpaper_tab(), tr("gui.settings.tab.wallpaper"))
        tabs.addTab(self._build_service_tab(), tr("gui.settings.tab.service"))
        layout.addWidget(tabs, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("gui.settings.save_apply"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("gui.common.cancel"))
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        self._buttons = buttons
        layout.addWidget(buttons)

        self._load_values()

    # ---- 构建 ----

    def _build_appearance_tab(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        box = QGroupBox(tr("gui.settings.group.appearance"))
        form = QFormLayout(box)

        self._theme_combo = QComboBox()
        for value, label_key in THEME_OPTIONS:
            self._theme_combo.addItem(tr(label_key), value)
        form.addRow(tr("gui.settings.theme.label"), self._theme_combo)
        theme_hint = QLabel(tr("gui.settings.theme.hint"))
        theme_hint.setWordWrap(True)
        theme_hint.setStyleSheet(
            f"color: {theme.colors()['placeholder']}; font-size: 11px;"
        )
        form.addRow("", theme_hint)

        self._lang_combo = QComboBox()
        for value, label_key in LANGUAGE_OPTIONS:
            self._lang_combo.addItem(tr(label_key), value)
        form.addRow(tr("gui.settings.language.label"), self._lang_combo)
        lang_hint = QLabel(tr("gui.settings.language.hint"))
        lang_hint.setWordWrap(True)
        lang_hint.setStyleSheet(
            f"color: {theme.colors()['placeholder']}; font-size: 11px;"
        )
        form.addRow("", lang_hint)

        outer.addWidget(box)
        outer.addStretch(1)
        return page

    def _build_schedule_tab(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)

        self._solar_radio = QPushButton()
        self._solar_radio.setCheckable(True)
        self._solar_radio.setText(tr("gui.settings.mode.solar"))
        self._manual_radio = QPushButton()
        self._manual_radio.setCheckable(True)
        self._manual_radio.setText(tr("gui.settings.mode.manual"))
        for radio in (self._solar_radio, self._manual_radio):
            radio.setAutoExclusive(True)
            radio.clicked.connect(self._sync_mode_widgets)

        mode_box = QGroupBox(tr("gui.settings.group.mode"))
        mode_layout = QVBoxLayout(mode_box)
        mode_layout.addWidget(self._solar_radio)
        mode_layout.addWidget(self._manual_radio)
        outer.addWidget(mode_box)

        self._location_box = QGroupBox(tr("gui.settings.group.location"))
        form = QFormLayout(self._location_box)

        self._city_combo = QComboBox()
        self._city_combo.addItem(tr("gui.settings.custom"), None)
        for label_key, lat, lon in CITY_PRESETS:
            self._city_combo.addItem(tr(label_key), (lat, lon))
        self._city_combo.currentIndexChanged.connect(self._on_city_changed)
        form.addRow(tr("gui.settings.city_preset"), self._city_combo)

        self._lat_spin = QDoubleSpinBox()
        self._lat_spin.setRange(-90.0, 90.0)
        self._lat_spin.setDecimals(4)
        self._lat_spin.setSingleStep(0.1)
        form.addRow(tr("gui.settings.latitude"), self._lat_spin)

        self._lon_spin = QDoubleSpinBox()
        self._lon_spin.setRange(-180.0, 180.0)
        self._lon_spin.setDecimals(4)
        self._lon_spin.setSingleStep(0.1)
        form.addRow(tr("gui.settings.longitude"), self._lon_spin)

        self._locate_btn = QPushButton(tr("gui.settings.locate_via_ip"))
        self._locate_btn.clicked.connect(self._detect_location)
        form.addRow("", self._locate_btn)
        outer.addWidget(self._location_box)

        self._time_box = QGroupBox(tr("gui.settings.group.fixed_time"))
        time_form = QFormLayout(self._time_box)
        self._sunrise_edit = QTimeEdit()
        self._sunrise_edit.setDisplayFormat("HH:mm")
        time_form.addRow(tr("gui.settings.sunrise"), self._sunrise_edit)
        self._sunset_edit = QTimeEdit()
        self._sunset_edit.setDisplayFormat("HH:mm")
        time_form.addRow(tr("gui.settings.sunset"), self._sunset_edit)
        self._transition_spin = QSpinBox()
        self._transition_spin.setRange(0, 180)
        self._transition_spin.setSingleStep(5)
        self._transition_spin.setSuffix(" " + tr("gui.settings.transition_suffix"))
        time_form.addRow(tr("gui.settings.transition"), self._transition_spin)
        hint = QLabel(tr("gui.settings.transition_hint"))
        hint.setWordWrap(True)
        hint.setStyleSheet("color: palette(placeholder-text); font-size: 11px;")
        time_form.addRow("", hint)
        outer.addWidget(self._time_box)

        outer.addStretch(1)
        return page

    def _build_wallpaper_tab(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)

        box = QGroupBox(tr("gui.settings.group.wallpaper"))
        form = QFormLayout(box)
        self._fill_combo = QComboBox()
        for value, label_key in FILL_MODE_OPTIONS:
            self._fill_combo.addItem(tr(label_key), value)
        form.addRow(tr("gui.settings.fill_mode"), self._fill_combo)

        self._command_edit = QLineEdit()
        self._command_edit.setPlaceholderText(tr("gui.settings.command_placeholder"))
        form.addRow(tr("gui.settings.custom_command"), self._command_edit)
        outer.addWidget(box)

        sync_box = QGroupBox(tr("gui.settings.group.sync"))
        sync_layout = QVBoxLayout(sync_box)
        self._sync_lock_check = QCheckBox(tr("gui.settings.sync_lock"))
        self._sync_login_check = QCheckBox(tr("gui.settings.sync_login"))
        sync_layout.addWidget(self._sync_lock_check)
        sync_layout.addWidget(self._sync_login_check)

        path_row = QHBoxLayout()
        path_row.addWidget(QLabel(tr("gui.settings.login_path")))
        self._login_path_edit = QLineEdit()
        self._login_path_edit.setReadOnly(True)
        path_row.addWidget(self._login_path_edit, 1)
        sync_layout.addLayout(path_row)

        self._login_status = QLabel()
        self._login_status.setWordWrap(True)
        sync_layout.addWidget(self._login_status)
        outer.addWidget(sync_box)

        outer.addStretch(1)
        return page

    def _build_service_tab(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)

        status_box = QGroupBox(tr("gui.settings.group.service"))
        status_layout = QVBoxLayout(status_box)
        self._service_status_label = QLabel()
        self._service_status_label.setWordWrap(True)
        status_layout.addWidget(self._service_status_label)

        self._autostart_check = QCheckBox(tr("gui.settings.autostart.label"))
        self._autostart_check.toggled.connect(self._on_autostart_toggled)
        status_layout.addWidget(self._autostart_check)

        self._autostart_hint = QLabel(tr("gui.settings.autostart.hint"))
        self._autostart_hint.setWordWrap(True)
        self._autostart_hint.setStyleSheet(
            f"color: {theme.colors()['placeholder']}; font-size: 11px;"
        )
        status_layout.addWidget(self._autostart_hint)

        row = QHBoxLayout()
        for label_key, action in (
            ("gui.settings.install_enable", "install"),
            ("gui.settings.start", "start"),
            ("gui.settings.restart", "restart"),
            ("gui.settings.stop", "stop"),
        ):
            button = QPushButton(tr(label_key))
            button.clicked.connect(lambda *_, act=action: self._service_control(act))
            row.addWidget(button)
        row.addStretch(1)
        status_layout.addLayout(row)

        second = QHBoxLayout()
        logs_btn = QPushButton(tr("gui.settings.view_logs"))
        logs_btn.clicked.connect(self._show_logs)
        second.addWidget(logs_btn)
        login_btn = QPushButton(tr("gui.settings.login_setup"))
        login_btn.clicked.connect(self._open_login_setup)
        second.addWidget(login_btn)
        second.addStretch(1)
        status_layout.addLayout(second)
        outer.addWidget(status_box)

        outer.addStretch(1)
        self._refresh_service_status_async()
        return page

    # ---- 数据绑定 ----

    def _load_values(self) -> None:
        cfg = self._cfg
        manual = cfg.mode == "schedule"
        self._manual_radio.setChecked(manual)
        self._solar_radio.setChecked(not manual)

        self._lat_spin.setValue(cfg.latitude)
        self._lon_spin.setValue(cfg.longitude)
        for index in range(self._city_combo.count()):
            data = self._city_combo.itemData(index)
            if data and abs(data[0] - cfg.latitude) < 1e-6 and abs(data[1] - cfg.longitude) < 1e-6:
                self._city_combo.setCurrentIndex(index)
                break

        self._sunrise_edit.setTime(
            QTime.fromString(cfg.sunrise, "HH:mm") or QTime(6, 30)
        )
        self._sunset_edit.setTime(
            QTime.fromString(cfg.sunset, "HH:mm") or QTime(18, 30)
        )
        self._transition_spin.setValue(int(cfg.transition_minutes))

        index = self._fill_combo.findData(cfg.fill_mode or "")
        self._fill_combo.setCurrentIndex(index if index >= 0 else 0)
        self._command_edit.setText(" ".join(cfg.command) if cfg.command else "")

        self._sync_lock_check.setChecked(cfg.sync_lock_screen)
        self._sync_login_check.setChecked(cfg.sync_login_screen)
        self._login_path_edit.setText(cfg.login_wallpaper_path)

        self._update_login_status()
        self._sync_mode_widgets()

        index = self._theme_combo.findData(cfg.theme or "")
        self._theme_combo.setCurrentIndex(index if index >= 0 else 0)
        index = self._lang_combo.findData(cfg.language or "")
        self._lang_combo.setCurrentIndex(index if index >= 0 else 0)

    def _sync_mode_widgets(self) -> None:
        solar = self._solar_radio.isChecked()
        self._location_box.setEnabled(solar)
        self._time_box.setEnabled(not solar)

    def _on_city_changed(self, index: int) -> None:
        data = self._city_combo.itemData(index)
        if data:
            self._lat_spin.setValue(data[0])
            self._lon_spin.setValue(data[1])

    def _update_login_status(self) -> None:
        path = self._login_path_edit.text().strip()
        ready = is_login_sync_initialized(path)
        if ready:
            self._login_status.setText(tr("gui.settings.login_ready"))
            self._login_status.setStyleSheet(
                f"color: {theme.colors()['status_ok']}; font-weight: 600;"
            )
        else:
            self._login_status.setText(tr("gui.settings.login_pending"))
            self._login_status.setStyleSheet(
                f"color: {theme.colors()['status_warn']}; font-weight: 600;"
            )

    def _refresh_service_status_async(self) -> None:
        self._service_status_label.setText(tr("gui.settings.service_checking"))
        self._run(
            backend.query_service_status,
            self._apply_service_status,
            self._on_service_status_error,
        )

    def _apply_service_status(self, status: backend.ServiceStatus) -> None:
        self._service_status = status
        if not status.installed:
            text = tr("gui.settings.service_not_installed", path=status.unit_path)
            # 手动 `ddw daemon`（没装单元）也算在跑，这里必须和状态栏给出同一结论。
            if status.running:
                text += "\n" + backend.format_daemon_state(status, "settings")
            self._service_status_label.setText(text)
        else:
            self._service_status_label.setText(
                tr(
                    "gui.settings.service_status",
                    path=status.unit_path,
                    active=backend.localize_service_state(status.active_state),
                    enabled=backend.localize_service_state(status.enabled_state),
                    running=backend.format_daemon_state(status, "settings"),
                )
            )
        self._sync_autostart_widgets(status)

    def _on_service_status_error(self, _message: str) -> None:
        self._service_status_label.setText(tr("gui.settings.status_unknown"))
        self._autostart_check.blockSignals(True)
        self._autostart_check.setChecked(False)
        self._autostart_check.blockSignals(False)
        self._autostart_check.setEnabled(False)
        self._autostart_hint.setText(tr("gui.settings.autostart.disabled_unknown"))

    def _sync_autostart_widgets(self, status: backend.ServiceStatus) -> None:
        check = self._autostart_check
        check.blockSignals(True)
        check.setChecked(status.autostart_enabled)
        check.blockSignals(False)

        if not backend.systemd_available():
            hint_key = "gui.settings.autostart.disabled_no_systemd"
            can_toggle = False
        elif not status.installed:
            hint_key = "gui.settings.autostart.disabled_not_installed"
            can_toggle = False
        elif status.enabled_state == "static":
            hint_key = "gui.settings.autostart.disabled_static"
            can_toggle = False
        elif not status.autostart_can_toggle:
            hint_key = "gui.settings.autostart.disabled_unknown"
            can_toggle = False
        elif status.enabled_state == "enabled-runtime":
            hint_key = "gui.settings.autostart.runtime_only"
            can_toggle = True
        else:
            hint_key = "gui.settings.autostart.hint"
            can_toggle = True

        check.setEnabled(can_toggle and not self._autostart_busy)
        self._autostart_hint.setText(tr(hint_key))

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._autostart_busy:
            return
        self._set_autostart_busy(True)

        def done(_message: object) -> None:
            self._set_autostart_busy(False)
            self.service_changed.emit()
            self._refresh_service_status_async()

        def failed(message: str) -> None:
            self._set_autostart_busy(False)
            self._autostart_check.blockSignals(True)
            self._autostart_check.setChecked(not checked)
            self._autostart_check.blockSignals(False)
            QMessageBox.warning(
                self,
                tr("gui.settings.service_failed"),
                tr("gui.settings.autostart.failed", error=message),
            )

        self._run(lambda: backend.set_service_enabled(checked), done, failed)

    def _set_autostart_busy(self, busy: bool) -> None:
        """操作期间禁用按钮：done() 只等 5s，避免关窗时销毁仍在跑的 QThread。"""
        self._autostart_busy = busy
        self._autostart_check.setEnabled(not busy)
        self._buttons.setEnabled(not busy)

    # ---- 动作 ----

    def _detect_location(self) -> None:
        self._locate_btn.setEnabled(False)
        self._locate_btn.setText(tr("gui.settings.locating"))

        def done(result: object) -> None:
            self._locate_btn.setEnabled(True)
            self._locate_btn.setText(tr("gui.settings.locate_via_ip"))
            if isinstance(result, dict):
                self._lat_spin.setValue(float(result.get("latitude", 0.0)))
                self._lon_spin.setValue(float(result.get("longitude", 0.0)))
                city = result.get("city") or result.get("country") or tr("gui.common.unknown")
                self._locate_btn.setText(tr("gui.settings.located", city=city))

        def failed(message: str) -> None:
            self._locate_btn.setEnabled(True)
            self._locate_btn.setText(tr("gui.settings.locate_via_ip"))
            QMessageBox.warning(self, tr("gui.settings.locate_failed"), message)

        self._run(lambda: self._cli.locate(save=False), done, failed)

    def _service_control(self, action: str) -> None:
        def done(message: object) -> None:
            self.service_changed.emit()
            self._refresh_service_status_async()
            QMessageBox.information(self, tr("gui.settings.service_title"), str(message))

        def failed(message: str) -> None:
            QMessageBox.warning(self, tr("gui.settings.service_failed"), message)

        if action == "install":
            task = lambda: self._cli.service_install(enable=True)  # noqa: E731
        else:
            task = lambda: backend.control_user_service(action)  # noqa: E731
        self._run(task, done, failed)

    def _show_logs(self) -> None:
        LogDialog(self).exec()

    def _open_login_setup(self) -> None:
        from .dialogs import LoginSetupDialog

        LoginSetupDialog(self._cli, self._login_path_edit.text(), self).exec()
        self._update_login_status()

    def _save(self) -> None:
        mode = "schedule" if self._manual_radio.isChecked() else "solar"
        sunrise = self._sunrise_edit.time().toString("HH:mm")
        sunset = self._sunset_edit.time().toString("HH:mm")

        if mode == "schedule" and sunrise == sunset:
            QMessageBox.warning(
                self, tr("gui.settings.invalid_time_title"), tr("gui.settings.invalid_time_body")
            )
            return

        command_text = self._command_edit.text().strip()
        old_language = self._cfg.language
        cfg = backend.DdwConfig(
            theme_path=self._cfg.theme_path,
            mode=mode,
            paused=self._cfg.paused,
            latitude=self._lat_spin.value(),
            longitude=self._lon_spin.value(),
            sunrise=sunrise,
            sunset=sunset,
            transition_minutes=self._transition_spin.value(),
            fill_mode=self._fill_combo.currentData() or None,
            command=command_text.split() if command_text else None,
            sync_lock_screen=self._sync_lock_check.isChecked(),
            sync_login_screen=self._sync_login_check.isChecked(),
            login_wallpaper_path=self._login_path_edit.text().strip()
            or backend.DEFAULT_LOGIN_WALLPAPER_PATH,
            language=self._lang_combo.currentData() or "",
            theme=self._theme_combo.currentData() or "",
        )

        try:
            path = backend.save_config(cfg)
        except OSError as exc:
            QMessageBox.critical(
                self, tr("gui.settings.save_failed_title"), tr("gui.settings.save_failed_body", error=exc)
            )
            return

        def notify_daemon() -> str:
            try:
                return self._cli.reload_daemon()
            except DdwCliError:
                return ""

        def done(_result: object) -> None:
            self._cfg = cfg
            theme.apply(cfg.theme)  # 主题立即生效
            self._update_login_status()
            self.config_saved.emit()
            QMessageBox.information(
                self,
                tr("gui.settings.saved_title"),
                tr("gui.settings.saved_body", path=path),
            )
            if cfg.language != old_language:
                QMessageBox.information(
                    self,
                    tr("gui.settings.language.restart_title"),
                    tr("gui.settings.language.restart_needed"),
                )
            self.accept()

        self._run(notify_daemon, done)

    # ---- 线程 ----

    def _run(self, fn, on_ok, on_err=None) -> None:
        worker = WorkerTask(fn, self)
        self._pending[worker] = (on_ok, on_err)
        self._workers.add(worker)
        # 必须连到 QObject 的槽上：直接连普通 lambda 会在工作线程里执行，
        # 而回调里全是弹框、改控件这类只能在 GUI 线程做的事。
        worker.finished_ok.connect(self._task_ok)
        worker.failed.connect(self._task_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    @pyqtSlot(object)
    def _task_ok(self, result: object) -> None:
        self._finish(self.sender(), result, None)

    @pyqtSlot(str)
    def _task_failed(self, message: str) -> None:
        self._finish(self.sender(), None, message)

    def _finish(self, worker: object, result: object, error: str | None) -> None:
        callbacks = self._pending.pop(worker, None)
        self._workers.discard(worker)
        if callbacks is None:
            return
        on_ok, on_err = callbacks
        if error is None:
            on_ok(result)
        else:
            (on_err or self._default_error)(error)

    def done(self, result: int) -> None:
        # 关闭前等后台线程收尾，否则析构会销毁运行中的 QThread 并 abort。
        for worker in list(self._workers):
            worker.wait(5000)
        self._workers.clear()
        self._pending.clear()
        super().done(result)

    def _default_error(self, message: str) -> None:
        QMessageBox.warning(self, tr("gui.error.title"), message)


class LogDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("gui.log.title"))
        self.resize(760, 520)

        layout = QVBoxLayout(self)
        self._view = QPlainTextEdit()
        self._view.setReadOnly(True)
        layout.addWidget(self._view, 1)

        row = QHBoxLayout()
        refresh = QPushButton(tr("gui.log.refresh"))
        refresh.clicked.connect(self._load)
        row.addWidget(refresh)
        row.addStretch(1)
        close = QPushButton(tr("gui.common.close"))
        close.clicked.connect(self.accept)
        row.addWidget(close)
        layout.addLayout(row)

        self._load()

    def _load(self) -> None:
        self._view.setPlainText(backend.fetch_service_logs(200))
