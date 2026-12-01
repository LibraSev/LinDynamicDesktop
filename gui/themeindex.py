"""主题信息索引。

`ddw info --json` 对一个尚未解压的主题包要解压上百 MB（Mojave 132MB），
启动时对库里每个主题都跑一遍会让窗口十几秒才出来。

所以这里把上一次的 `info` 结果按 (路径, size, mtime_ns) 缓存到
`~/.cache/ddw/gui-index.json`：启动只做文件系统扫描（毫秒级），
未命中或已失效的主题显示"点击加载预览…"，选中时再异步补齐。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import backend

_VERSION = 1
_DATA: dict[str, dict[str, Any]] | None = None


def _index_path() -> Path:
    return backend.cache_dir().parent / "gui-index.json"


def _signature(path: Path) -> dict[str, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _ensure_loaded() -> dict[str, dict[str, Any]]:
    global _DATA
    if _DATA is not None:
        return _DATA

    data: dict[str, dict[str, Any]] = {}
    try:
        raw = json.loads(_index_path().read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get("version") == _VERSION:
            entries = raw.get("entries")
            if isinstance(entries, dict):
                data = {
                    str(key): value
                    for key, value in entries.items()
                    if isinstance(value, dict)
                }
    except (OSError, ValueError):
        data = {}

    _DATA = data
    return _DATA


def _flush() -> None:
    data = _ensure_loaded()
    path = _index_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"version": _VERSION, "entries": data}, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except OSError:
        # 索引只是加速手段，写失败不影响功能。
        pass


def get(path: Path) -> dict[str, Any] | None:
    data = _ensure_loaded()
    record = data.get(str(path))
    if not isinstance(record, dict):
        return None
    if record.get("sig") != _signature(path):
        return None
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else None


def put(path: Path, payload: dict[str, Any]) -> None:
    sig = _signature(path)
    if sig is None:
        return
    _ensure_loaded()[str(path)] = {"sig": sig, "payload": payload}
    _flush()


def prune(existing: set[str]) -> None:
    """丢掉已经不存在的主题条目，避免索引无限增长。"""
    data = _ensure_loaded()
    stale = [key for key in data if key not in existing]
    if not stale:
        return
    for key in stale:
        data.pop(key, None)
    _flush()
