"""缩略图解码缓存。

关键点：`QPixmap(path)` 会先把整张原图全量解码，再 `scaled()` 缩小。
Mojave 主题是 16 张 4K JPEG，单张全解码约 80–200ms，构筑 16 格时间线会
阻塞主线程 1.5–3 秒；而这段卡顿恰好发生在 `ddw info` 返回之后，看起来
像是"转圈很久然后又硬卡一下"。

这里改用 `QImageReader.setScaledSize()`，让 libjpeg 在解码阶段就按目标尺寸
输出（DCT 1/8 缩放，通常快一个数量级），再配合 LRU 缓存避免重复解码。
"""

from __future__ import annotations

import math
from collections import OrderedDict
from pathlib import Path

from PyQt6.QtCore import QSize
from PyQt6.QtGui import QImage, QImageReader, QPixmap

_MAX_ENTRIES = 320

_CACHE: "OrderedDict[tuple[str, int, int, int], QPixmap]" = OrderedDict()


def _decode_scaled(path: Path, width: int, height: int) -> QImage | None:
    """在解码阶段就缩放到目标尺寸并居中裁剪。

    返回 QImage 而不是 QPixmap：QImage 可以在工作线程里安全创建，
    QPixmap 必须留在 GUI 线程。
    """
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    source = reader.size()
    if source.isValid() and source.width() > 0 and source.height() > 0:
        scale = max(width / source.width(), height / source.height())
        reader.setScaledSize(
            QSize(
                max(1, math.ceil(source.width() * scale)),
                max(1, math.ceil(source.height() * scale)),
            )
        )

    image = reader.read()
    if image.isNull():
        return None
    if image.width() > width or image.height() > height:
        x = max(0, (image.width() - width) // 2)
        y = max(0, (image.height() - height) // 2)
        image = image.copy(x, y, width, height)
    return image


def load_thumb(path: Path | str | None, width: int, height: int) -> QPixmap | None:
    """返回按宽高居中等比裁剪的缩略图；不可读时返回 None（调用方负责画占位）。

    只能在 GUI 线程调用。
    """
    if path is None or width <= 0 or height <= 0:
        return None

    target = Path(path)
    try:
        if not target.is_file():
            return None
        stat = target.stat()
    except OSError:
        return None

    key = (str(target), stat.st_mtime_ns, width, height)
    cached = _CACHE.get(key)
    if cached is not None:
        _CACHE.move_to_end(key)
        return cached

    image = _decode_scaled(target, width, height)
    if image is None:
        return None

    pixmap = QPixmap.fromImage(image)
    _remember(key, pixmap)
    return pixmap


def peek(path: Path | str | None, width: int, height: int) -> QPixmap | None:
    """只查缓存，绝不触发解码。用于"命中就立刻贴上，未命中交给后台"。"""
    if path is None:
        return None
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    key = (str(path), stat.st_mtime_ns, width, height)
    hit = _CACHE.get(key)
    if hit is not None:
        _CACHE.move_to_end(key)
    return hit


def load_image(path: Path | str | None, width: int, height: int) -> QImage | None:
    """工作线程用的解码入口（QImage 线程安全，QPixmap 不是）。"""
    if path is None or width <= 0 or height <= 0:
        return None
    target = Path(path)
    try:
        if not target.is_file():
            return None
    except OSError:
        return None
    return _decode_scaled(target, width, height)


def remember(path: Path | str, width: int, height: int, pixmap: QPixmap) -> None:
    """把工作线程解码好的结果登记进缓存，免得下次再解一遍。"""
    try:
        stat = Path(path).stat()
    except OSError:
        return
    _remember((str(path), stat.st_mtime_ns, width, height), pixmap)


def _remember(key: tuple[str, int, int, int], pixmap: QPixmap) -> None:
    _CACHE[key] = pixmap
    while len(_CACHE) > _MAX_ENTRIES:
        _CACHE.popitem(last=False)


def clear() -> None:
    _CACHE.clear()


def stats() -> tuple[int, int]:
    """(条目数, 估算内存字节数)，供 --self-test 打印。"""
    pixels = sum(pm.width() * pm.height() for pm in _CACHE.values())
    return len(_CACHE), pixels * 4
