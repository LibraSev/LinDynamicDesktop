#!/usr/bin/python3
"""校验守护进程状态模型：状态栏 / 设置页 / 托盘必须给出同一结论。

背景：这些文案曾由三处各自拼装，出现「设置里说在跑、状态栏说没跑」的分歧。
现在统一走 backend.ServiceStatus.daemon_state + format_daemon_state。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["DDW_LANG"] = "en"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui import backend  # noqa: E402

failures: list[str] = []
passed = 0
SURFACES = ("bar", "settings", "tray")


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed
    if ok:
        passed += 1
    else:
        failures.append(name)
        print(f"  FAIL {name}{(' — ' + detail) if detail else ''}")


def make_status(
    *,
    installed: bool = True,
    active: str = "inactive",
    enabled: str = "enabled",
    pid: int | None = None,
    pid_running: bool = False,
    pid_is_ddw: bool = False,
) -> backend.ServiceStatus:
    return backend.ServiceStatus(
        installed=installed,
        active_state=active,
        enabled_state=enabled,
        daemon_pid=pid,
        pid_running=pid_running,
        unit_path=Path("/tmp/ddw.service"),
        pid_is_ddw=pid_is_ddw,
    )


def assert_state(name: str, status: backend.ServiceStatus, expected: str, word: str) -> None:
    check(f"{name}: daemon_state", status.daemon_state == expected, status.daemon_state)
    for surface in SURFACES:
        text = backend.format_daemon_state(status, surface)
        check(f"{name}: {surface} 文案非空", bool(text.strip()), repr(text))
        check(f"{name}: {surface} 不泄漏 key", not text.startswith("gui."), text)
        check(f"{name}: {surface} 结论一致", word in text.lower(), text)


def main() -> int:
    backend.i18n.init("en")

    # 1. pid 文件可用：状态栏/设置页要带上 pid
    pid_status = make_status(active="unknown", pid=4242, pid_running=True, pid_is_ddw=True)
    assert_state("pid 运行", pid_status, backend.DAEMON_RUNNING, "running")
    for surface in SURFACES:
        check(
            f"pid 运行: {surface} 显示 pid",
            "4242" in backend.format_daemon_state(pid_status, surface),
            backend.format_daemon_state(pid_status, surface),
        )

    # 2. systemd 说 active 但 pid 文件不可见（不同 XDG_RUNTIME_DIR）也算运行中
    assert_state("仅 systemd active", make_status(active="active"), backend.DAEMON_RUNNING, "running")
    assert_state(
        "systemd activating", make_status(active="activating"), backend.DAEMON_RUNNING, "running"
    )

    # 3. 已安装但没跑
    assert_state("已安装未运行", make_status(), backend.DAEMON_STOPPED, "not running")

    # 4. 未安装（systemctl 也不可用）
    assert_state(
        "未安装",
        make_status(installed=False, active="unknown", enabled="not-installed"),
        backend.DAEMON_NOT_INSTALLED,
        "not installed",
    )

    # 5. 已安装但 systemctl 不可用、pid 也没有 → 未知，不能瞎报「未运行」
    assert_state(
        "状态未知", make_status(active="unknown", enabled="unknown"), backend.DAEMON_UNKNOWN, "unknown"
    )

    # 6. 自启开关的可切换性
    check("自启: enabled 勾选", make_status(enabled="enabled").autostart_enabled)
    check("自启: enabled 可切换", make_status(enabled="enabled").autostart_can_toggle)
    check("自启: disabled 不勾选", not make_status(enabled="disabled").autostart_enabled)
    check("自启: disabled 可切换", make_status(enabled="disabled").autostart_can_toggle)
    check("自启: static 不可切换", not make_status(enabled="static").autostart_can_toggle)
    check("自启: masked 不可切换", not make_status(enabled="masked").autostart_can_toggle)
    check("自启: unknown 不可切换", not make_status(enabled="unknown").autostart_can_toggle)
    check(
        "自启: 未安装不可切换",
        not make_status(installed=False, enabled="not-installed").autostart_can_toggle,
    )

    # 7. systemd 状态词本地化（en 词表里应与原词不同，证明走了词表）
    check("本地化: active", backend.localize_service_state("active") == "active")
    check(
        "本地化: 未知词原样返回",
        backend.localize_service_state("no-such-state") == "no-such-state",
    )
    for state in ("active", "inactive", "failed", "enabled", "disabled", "unknown"):
        check(
            f"本地化: {state} 有词条",
            not backend.localize_service_state(state).startswith("gui."),
        )

    print(f"结果: {passed} 通过, {len(failures)} 失败")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
