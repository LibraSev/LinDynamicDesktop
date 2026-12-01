#!/usr/bin/python3
"""ddw-gui 启动入口。

同时解决两个问题：
1. 隐式相对导入 —— 把包含 `gui/` 包的目录插入 sys.path，仓库内与安装后都能跑；
2. 解释器选择 —— Arch 上 PyQt6 装在系统 Python 里，PATH 上的 `python3` 未必有，
   所以启动器（~/.local/bin/ddw-gui）会把解释器固定成 /usr/bin/python3。
"""

from __future__ import annotations

import os
import sys


def _bootstrap() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    if root not in sys.path:
        sys.path.insert(0, root)

    # gui.i18n 只依赖标准库，可以放在 PyQt6 之前导入；界面语言此时就已确定。
    from gui.i18n import tr

    if sys.version_info < (3, 10):
        sys.stderr.write(
            tr("gui.error.need_python", version=sys.version.split()[0]) + "\n"
        )
        return 78

    try:
        import PyQt6.QtCore  # noqa: F401
    except ModuleNotFoundError:
        sys.stderr.write(tr("gui.error.need_pyqt6", exe=sys.executable) + "\n")
        return 78

    from gui.app import main

    return main(sys.argv)


if __name__ == "__main__":
    raise SystemExit(_bootstrap())
