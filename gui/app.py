"""应用启动：参数解析、单实例、托盘与主窗口装配。"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

from .backend import DdwCli, load_config
from .i18n import seed_from_config
from .i18n import tr
from .main_window import MainWindow
from .theme import apply as apply_theme
from .theme import connect_system_changes
from .widgets import create_app_icon


class SingleInstance(QObject):
    """基于 QLocalServer 的单实例保护（不依赖 DBus，offscreen 下也能测）。

    注意 QLocalServer 会把 socket 建在 /tmp 而不是 XDG_RUNTIME_DIR，所以名字是
    全局的：测试或并行实例需要靠 DDW_GUI_INSTANCE 换一个命名空间，否则会和
    用户真实运行的窗口抢同一个 socket。
    """

    activated = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        suffix = os.environ.get("DDW_GUI_INSTANCE", "").strip()
        self._name = f"ddw-gui-{os.geteuid()}"
        if suffix:
            self._name = f"{self._name}-{suffix}"
        self._server: QLocalServer | None = None

    def acquire(self) -> bool:
        """True 表示可以继续启动；False 表示已有实例（并已唤醒它）。"""
        probe = QLocalSocket()
        probe.connectToServer(self._name)
        if probe.waitForConnected(300):
            probe.write(b"activate\n")
            probe.flush()
            probe.waitForBytesWritten(300)
            probe.disconnectFromServer()
            return False

        # 上次异常退出可能留下失效的 socket 文件，先清掉再监听。
        QLocalServer.removeServer(self._name)
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_new_connection)
        if not self._server.listen(self._name):
            # 监听失败不该阻止程序启动，最坏情况就是少一层单实例保护。
            sys.stderr.write(
                tr("gui.error.socket", name=self._name, error=self._server.errorString()) + "\n"
            )
            self._server = None
        return True

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            QLocalServer.removeServer(self._name)
            self._server = None

    def _on_new_connection(self) -> None:
        assert self._server is not None
        socket = self._server.nextPendingConnection()
        if socket is not None:
            socket.deleteLater()
        self.activated.emit()


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ddw-gui",
        description=tr("gui.app.description"),
        add_help=True,
    )
    parser.add_argument("--theme", type=Path, help=tr("gui.arg.theme"))
    parser.add_argument("--no-tray", action="store_true", help=tr("gui.arg.no_tray"))
    parser.add_argument(
        "--self-test",
        action="store_true",
        help=tr("gui.arg.self_test"),
    )
    parser.add_argument("--version", action="version", version="ddw-gui 0.1.0")
    return parser.parse_args(argv[1:])


def main(argv: list[str]) -> int:
    cfg = load_config()
    seed_from_config(cfg.language)
    options = _parse_args(argv)

    app = QApplication([argv[0]])
    app.setApplicationName("ddw-gui")
    app.setApplicationDisplayName(tr("gui.app.display_name"))
    app.setOrganizationName("ddw")
    app.setDesktopFileName("ddw-gui")
    # 主题必须在任何图标/窗口创建之前应用，否则 palette 变化不会回灌已建部件。
    apply_theme(cfg.theme)
    connect_system_changes()
    app.setWindowIcon(create_app_icon())

    instance = SingleInstance(app)
    if not options.self_test and not instance.acquire():
        print(tr("gui.single_instance"))
        return 0

    cli = DdwCli()
    try:
        cli.ensure_binary()
    except Exception as exc:  # noqa: BLE001 - 缺二进制时给出可操作提示而非栈
        sys.stderr.write(f"ddw-gui: {exc}\n")
        return 78

    allow_tray = not options.no_tray
    if allow_tray and not QSystemTrayIcon.isSystemTrayAvailable():
        allow_tray = False

    window = MainWindow(cli, allow_tray=allow_tray, initial_theme=options.theme)
    # 没有托盘时关掉最后一个窗口就应该退出，否则会变成没有界面的幽灵进程。
    app.setQuitOnLastWindowClosed(allow_tray is False)

    instance.activated.connect(window._show_window)

    if options.self_test:
        def on_self_test(code: int) -> None:
            # 必须先让窗口把后台线程收干净，再退出事件循环；
            # 否则 QWidget 析构时会销毁仍在运行的 QThread 并 abort()。
            window._shutdown()
            app.exit(code)

        window.self_test_finished.connect(on_self_test)
        window.start_self_test(options.theme)

    window.show()

    try:
        code = app.exec()
    finally:
        window._shutdown()
        instance.release()
    return int(code)
