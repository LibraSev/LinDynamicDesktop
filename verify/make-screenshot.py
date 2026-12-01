#!/usr/bin/python3
"""生成 README 用的界面截图。

用 offscreen 平台渲染真实窗口，不需要图形会话，也不需要窗口管理器：

    ./verify/make-screenshot.py ~/下载/Mojave_Desert.ddw docs/screenshot.png

之所以值得做成脚本而不是随手截屏：主题、时段、时间线内容都会随时间变化，
需要重新出图时能一条命令复现。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="渲染 ddw-gui 截图")
    parser.add_argument("theme", type=Path, help="用于截图的主题（.ddw 或目录）")
    parser.add_argument("output", type=Path, nargs="?", default=Path("docs/screenshot.png"))
    parser.add_argument("--width", type=int, default=1180)
    parser.add_argument("--height", type=int, default=780)
    parser.add_argument("--wait", type=float, default=2.5, help="信息就绪后再等几秒让缩略图解码完")
    parser.add_argument(
        "--warm",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="逐个选中列表项，让所有主题缩略图都渲染出来（默认开启）",
    )
    parser.add_argument("--warm-delay", type=float, default=2.5, help="预热时每个主题的停留秒数")
    parser.add_argument(
        "--lang",
        default="zh-CN",
        choices=["zh-CN", "en"],
        help="截图所用界面语言，写入 DDW_LANG（默认 zh-CN）",
    )
    args = parser.parse_args()

    if not args.theme.exists():
        sys.stderr.write(f"主题不存在: {args.theme}\n")
        return 2

    # 必须在任何 tr() 之前设置，否则界面语言会被首次调用固化。
    os.environ["DDW_LANG"] = args.lang
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtWidgets import QApplication

    from gui.backend import DdwCli
    from gui.main_window import MainWindow

    app = QApplication([sys.argv[0]])
    app.setApplicationName("ddw-gui")

    window = MainWindow(DdwCli(), allow_tray=False, initial_theme=args.theme)
    window.resize(args.width, args.height)

    # 截图里不需要"未检测到系统托盘"这类运行环境提示（offscreen 下必然出现）。
    window._status_note.setText("")
    # offscreen 无用户会话总线，服务状态会显示 D-Bus 连接失败；清空它避免截图里混入噪声。
    window._service_label.setText("")

    # 主题可能已在主题库里（那就不是第一行），按路径精确选中。
    target = args.theme.resolve()
    for row in range(window._theme_list.count()):
        item = window._theme_list.item(row)
        index = item.data(Qt.ItemDataRole.UserRole)
        if index is not None and window._entries[index].path.resolve() == target:
            window._theme_list.setCurrentRow(row)
            break

    window.show()

    state = {"deadline": time.monotonic() + 240, "armed": None, "warm_done": not args.warm}
    output = args.output

    # 预热：依次选中每一行，让列表里的日夜拼图都解码出来。
    # 不做这一步的话，未选中的主题会停留在"点击加载预览…"的占位渐变上。
    if args.warm:
        rows = list(range(window._theme_list.count()))
        warm = {"i": 0, "next": time.monotonic() + 0.5}

        def warm_step() -> None:
            now = time.monotonic()
            if now < warm["next"]:
                return
            if warm["i"] < len(rows):
                window._theme_list.setCurrentRow(rows[warm["i"]])
                window._info_token += 1
                window._on_selection_settled()
                warm["i"] += 1
                warm["next"] = now + args.warm_delay
                return
            # 预热完再回到目标主题
            for row in rows:
                item = window._theme_list.item(row)
                index = item.data(Qt.ItemDataRole.UserRole)
                if index is not None and window._entries[index].path.resolve() == target:
                    window._theme_list.setCurrentRow(row)
                    window._info_token += 1
                    window._on_selection_settled()
                    break
            warm_timer.stop()
            state["warm_done"] = True

        warm_timer = QTimer()
        warm_timer.setInterval(150)
        warm_timer.timeout.connect(warm_step)
        warm_timer.start()

    def capture() -> None:
        output.parent.mkdir(parents=True, exist_ok=True)
        window._service_label.setText("")
        pixmap = window.grab()
        if pixmap.isNull():
            print("FAILED: grab() 返回空 pixmap")
            window._shutdown()
            app.exit(1)
            return
        if not pixmap.save(str(output)):
            print(f"FAILED: 无法写入 {output}")
            window._shutdown()
            app.exit(1)
            return
        print(f"OK {output} ({pixmap.width()}x{pixmap.height()})")
        window._shutdown()
        app.exit(0)

    def poll() -> None:
        if time.monotonic() > state["deadline"]:
            print("FAILED: 等待主题信息超时")
            window._shutdown()
            app.exit(1)
            return
        if not state["warm_done"]:
            return  # 预热期间不要抢在中间状态截图
        entry = window._selected
        if entry is None or entry.info_payload is None:
            return
        # 信息到位后还要等时间线缩略图在后台解码完
        if state["armed"] is None:
            state["armed"] = time.monotonic() + args.wait
            return
        if time.monotonic() >= state["armed"]:
            QTimer.singleShot(200, capture)

    timer = QTimer()
    timer.setInterval(150)
    timer.timeout.connect(poll)
    timer.start()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
