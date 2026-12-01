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


class SettingsDialog(QDialog):
    config_saved = pyqtSignal()

    def __init__(self, cli: DdwCli, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cli = cli
        self._pending: dict[WorkerTask, tuple] = {}
        self._workers: set[WorkerTask] = set()
        self.setWindowTitle("LinDynamicDesktop 设置")
        self.setMinimumWidth(620)

        self._cfg = backend.load_config()

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(self._build_schedule_tab(), "调度")
        tabs.addTab(self._build_wallpaper_tab(), "壁纸")
        tabs.addTab(self._build_service_tab(), "服务")
        layout.addWidget(tabs, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("保存并应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load_values()

    # ---- 构建 ----

    def _build_schedule_tab(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)

        self._solar_radio = QPushButton()
        self._solar_radio.setCheckable(True)
        self._solar_radio.setText("按太阳位置（按经纬度实时计算日出日落）")
        self._manual_radio = QPushButton()
        self._manual_radio.setCheckable(True)
        self._manual_radio.setText("按固定时间（手动指定日出日落）")
        for radio in (self._solar_radio, self._manual_radio):
            radio.setAutoExclusive(True)
            radio.clicked.connect(self._sync_mode_widgets)

        mode_box = QGroupBox("调度方式")
        mode_layout = QVBoxLayout(mode_box)
        mode_layout.addWidget(self._solar_radio)
        mode_layout.addWidget(self._manual_radio)
        outer.addWidget(mode_box)

        self._location_box = QGroupBox("位置")
        form = QFormLayout(self._location_box)

        self._city_combo = QComboBox()
        self._city_combo.addItem("自定义…", None)
        for label, lat, lon in CITY_PRESETS:
            self._city_combo.addItem(label, (lat, lon))
        self._city_combo.currentIndexChanged.connect(self._on_city_changed)
        form.addRow("城市预设", self._city_combo)

        self._lat_spin = QDoubleSpinBox()
        self._lat_spin.setRange(-90.0, 90.0)
        self._lat_spin.setDecimals(4)
        self._lat_spin.setSingleStep(0.1)
        form.addRow("纬度", self._lat_spin)

        self._lon_spin = QDoubleSpinBox()
        self._lon_spin.setRange(-180.0, 180.0)
        self._lon_spin.setDecimals(4)
        self._lon_spin.setSingleStep(0.1)
        form.addRow("经度", self._lon_spin)

        self._locate_btn = QPushButton("通过 IP 自动定位")
        self._locate_btn.clicked.connect(self._detect_location)
        form.addRow("", self._locate_btn)
        outer.addWidget(self._location_box)

        self._time_box = QGroupBox("固定时间")
        time_form = QFormLayout(self._time_box)
        self._sunrise_edit = QTimeEdit()
        self._sunrise_edit.setDisplayFormat("HH:mm")
        time_form.addRow("日出", self._sunrise_edit)
        self._sunset_edit = QTimeEdit()
        self._sunset_edit.setDisplayFormat("HH:mm")
        time_form.addRow("日落", self._sunset_edit)
        self._transition_spin = QSpinBox()
        self._transition_spin.setRange(0, 180)
        self._transition_spin.setSingleStep(5)
        self._transition_spin.setSuffix(" 分钟")
        time_form.addRow("过渡时长", self._transition_spin)
        hint = QLabel("过渡时长指日出/日落这一段渐变的总时长，会平均分给该段的图片。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: palette(placeholder-text); font-size: 11px;")
        time_form.addRow("", hint)
        outer.addWidget(self._time_box)

        outer.addStretch(1)
        return page

    def _build_wallpaper_tab(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)

        box = QGroupBox("桌面壁纸")
        form = QFormLayout(box)
        self._fill_combo = QComboBox()
        for value, label in FILL_MODE_OPTIONS:
            self._fill_combo.addItem(label, value)
        form.addRow("填充模式", self._fill_combo)

        self._command_edit = QLineEdit()
        self._command_edit.setPlaceholderText("留空则使用 plasma-apply-wallpaperimage；用 %f 代表图片路径")
        form.addRow("自定义命令", self._command_edit)
        outer.addWidget(box)

        sync_box = QGroupBox("同步目标")
        sync_layout = QVBoxLayout(sync_box)
        self._sync_lock_check = QCheckBox("同步锁屏界面（kscreenlockerrc）")
        self._sync_login_check = QCheckBox("同步登录界面（Plasma Login Manager）")
        sync_layout.addWidget(self._sync_lock_check)
        sync_layout.addWidget(self._sync_login_check)

        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("登录壁纸路径"))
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

        status_box = QGroupBox("systemd 用户服务")
        status_layout = QVBoxLayout(status_box)
        self._service_status = QLabel()
        self._service_status.setWordWrap(True)
        status_layout.addWidget(self._service_status)

        row = QHBoxLayout()
        for label, action in (
            ("安装并启用", "install"),
            ("启动", "start"),
            ("重启", "restart"),
            ("停止", "stop"),
        ):
            button = QPushButton(label)
            button.clicked.connect(lambda *_, act=action: self._service_control(act))
            row.addWidget(button)
        row.addStretch(1)
        status_layout.addLayout(row)

        second = QHBoxLayout()
        logs_btn = QPushButton("查看日志…")
        logs_btn.clicked.connect(self._show_logs)
        second.addWidget(logs_btn)
        login_btn = QPushButton("登录界面初始化…")
        login_btn.clicked.connect(self._open_login_setup)
        second.addWidget(login_btn)
        second.addStretch(1)
        status_layout.addLayout(second)
        outer.addWidget(status_box)

        outer.addStretch(1)
        self._refresh_service_status()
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
            self._login_status.setText("状态：已初始化，日常切换无需 sudo。")
            self._login_status.setStyleSheet("color: #16a34a; font-weight: 600;")
        else:
            self._login_status.setText(
                "状态：尚未初始化。点击下方「登录界面初始化…」执行一次性 sudo 脚本后生效。"
            )
            self._login_status.setStyleSheet("color: #d97706; font-weight: 600;")

    def _refresh_service_status(self) -> None:
        status = backend.query_service_status()
        if not status.installed:
            self._service_status.setText(f"未安装。单元文件将写入 {status.unit_path}")
            return
        running = "运行中" if status.pid_is_ddw else "未运行"
        pid = f"（pid {status.daemon_pid}）" if status.pid_is_ddw else ""
        self._service_status.setText(
            f"已安装：{status.unit_path}\n"
            f"状态：{status.active_state} / {status.enabled_state} · 守护进程 {running}{pid}"
        )

    # ---- 动作 ----

    def _detect_location(self) -> None:
        self._locate_btn.setEnabled(False)
        self._locate_btn.setText("定位中…")

        def done(result: object) -> None:
            self._locate_btn.setEnabled(True)
            self._locate_btn.setText("通过 IP 自动定位")
            if isinstance(result, dict):
                self._lat_spin.setValue(float(result.get("latitude", 0.0)))
                self._lon_spin.setValue(float(result.get("longitude", 0.0)))
                city = result.get("city") or result.get("country") or "未知"
                self._locate_btn.setText(f"已定位：{city}")

        def failed(message: str) -> None:
            self._locate_btn.setEnabled(True)
            self._locate_btn.setText("通过 IP 自动定位")
            QMessageBox.warning(self, "定位失败", message)

        self._run(lambda: self._cli.locate(save=False), done, failed)

    def _service_control(self, action: str) -> None:
        def done(message: object) -> None:
            self._refresh_service_status()
            QMessageBox.information(self, "服务", str(message))

        def failed(message: str) -> None:
            QMessageBox.warning(self, "服务操作失败", message)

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
            QMessageBox.warning(self, "时间无效", "日出与日落时间不能相同。")
            return

        command_text = self._command_edit.text().strip()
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
        )

        try:
            path = backend.save_config(cfg)
        except OSError as exc:
            QMessageBox.critical(self, "保存失败", f"写入配置失败：{exc}")
            return

        def notify_daemon() -> str:
            try:
                return self._cli.reload_daemon()
            except DdwCliError:
                return ""

        def done(_result: object) -> None:
            self._cfg = cfg
            self.config_saved.emit()
            QMessageBox.information(
                self,
                "已保存",
                f"配置已写入 {path}\n守护进程已重新加载。",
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
        QMessageBox.warning(self, "操作失败", message)


class LogDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ddw.service 日志")
        self.resize(760, 520)

        layout = QVBoxLayout(self)
        self._view = QPlainTextEdit()
        self._view.setReadOnly(True)
        layout.addWidget(self._view, 1)

        row = QHBoxLayout()
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self._load)
        row.addWidget(refresh)
        row.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        layout.addLayout(row)

        self._load()

    def _load(self) -> None:
        self._view.setPlainText(backend.fetch_service_logs(200))
