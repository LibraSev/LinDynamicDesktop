"""Custom PyQt6 widgets for LinDynamicDesktop (ddw-gui)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QPointF, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import imagecache, theme
from .i18n import tr

SEGMENT_COLORS: dict[str, str] = {
    "sunrise": "#f59e0b",
    "day": "#38bdf8",
    "sunset": "#fb7185",
    "night": "#6366f1",
}
SEGMENT_KEYS: dict[str, str] = {
    "sunrise": "common.segment.sunrise",
    "day": "common.segment.day",
    "sunset": "common.segment.sunset",
    "night": "common.segment.night",
}
SEGMENT_FALLBACK_COLOR = "#64748b"


def segment_label(segment: str | None) -> str:
    """时段显示名；未知时段原样返回，方便主题包自定义。"""
    if not segment:
        return ""
    key = SEGMENT_KEYS.get(segment)
    return tr(key) if key else segment


def segment_color(segment: str | None) -> str:
    return SEGMENT_COLORS.get(segment or "", SEGMENT_FALLBACK_COLOR)


def format_iso_hhmm(iso_str: str | None) -> str:
    if not iso_str:
        return "--:--"
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%H:%M")
    except ValueError:
        return iso_str


_ICON_BASE = 64.0
# 应用/窗口图标：KWin 实测会请求 96px，2x 屏还要更大，所以铺满 16–256。
_APP_SIZES = (16, 22, 24, 32, 48, 64, 96, 128, 256)
# 托盘图标实际只用到 16–48，没必要为 6 个变体各生成 9 个尺寸。
_TRAY_SIZES = (16, 22, 24, 32, 48)
# 小于这个尺寸就不画时段色环：7px 的环在 16px 图标上会糊成一团色块。
_SEGMENT_MIN_SIZE = 24


def _render_icon(size: int, segment: str | None, dimmed: bool) -> QPixmap:
    """把图标画成指定像素尺寸。

    所有几何量以 64 为基准乘缩放系数。以前只画一张 64×64 交给 Qt 拉伸，
    任务栏请求 96px 时就会发虚；现在同一份绘制代码直接产出每个尺寸。
    """
    s = size / _ICON_BASE

    def px(value: float) -> float:
        return value * s

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    margin = px(4.0)
    rect = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    radius = px(14.0)
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    painter.setClipPath(clip)

    # Day gradient (left)
    day_grad = QLinearGradient(0, 0, size * 0.6, size)
    day_grad.setColorAt(0.0, QColor("#38bdf8"))
    day_grad.setColorAt(1.0, QColor("#f59e0b"))
    painter.fillRect(rect, day_grad)

    # Night gradient (diagonal right half)
    night_poly = QPolygonF(
        [
            QPointF(size * 0.62, 0),
            QPointF(size, 0),
            QPointF(size, size),
            QPointF(size * 0.36, size),
        ]
    )
    night_grad = QLinearGradient(size * 0.4, 0, size, size)
    night_grad.setColorAt(0.0, QColor("#312e81"))
    night_grad.setColorAt(1.0, QColor("#0f172a"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(night_grad)
    painter.drawPolygon(night_poly)

    # Sun circle
    painter.setBrush(QColor("#fef08a"))
    painter.drawEllipse(QPointF(px(21), px(23)), px(7.5), px(7.5))

    # Crescent moon
    moon_outer = QPainterPath()
    moon_outer.addEllipse(QPointF(px(44), px(41)), px(8.0), px(8.0))
    moon_cut = QPainterPath()
    moon_cut.addEllipse(QPointF(px(47.5), px(38.5)), px(6.8), px(6.8))
    painter.setBrush(QColor("#e0e7ff"))
    painter.drawPath(moon_outer.subtracted(moon_cut))

    # 时段色环：限制在圆角内、避开边框；暂停态不画
    if segment and segment in SEGMENT_COLORS and size >= _SEGMENT_MIN_SIZE and not dimmed:
        ring_w = max(0.5, px(1.5))
        painter.setClipPath(clip)
        painter.setBrush(QColor(theme.colors()[f"segment_{segment}"]))
        painter.setPen(QPen(QColor(15, 23, 42, 180), ring_w))
        painter.drawEllipse(QPointF(px(49.5), px(49.5)), px(6.5), px(6.5))
        painter.setClipping(False)

    # 暂停态：整体压暗 + 一道斜杠
    if dimmed:
        painter.setBrush(QColor(15, 23, 42, 150))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, radius, radius)
        painter.setPen(
            QPen(
                QColor(248, 250, 252, 220),
                max(1.5, px(5.0)),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawLine(QPointF(px(18), px(46)), QPointF(px(46), px(18)))

    # 边框最后画：半像素内缩 + 发丝线宽，避免小尺寸过粗与抗锯齿亮边
    line_w = max(0.5, px(1.0))
    border_rect = QRectF(
        rect.left() + line_w / 2,
        rect.top() + line_w / 2,
        rect.width() - line_w,
        rect.height() - line_w,
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(*theme.icon_border_rgba()), line_w))
    border_radius = max(1.0, radius - line_w / 2)
    painter.drawRoundedRect(border_rect, border_radius, border_radius)

    painter.end()
    return pixmap


def create_app_icon(
    segment: str | None = None,
    dimmed: bool = False,
    *,
    tray: bool = False,
) -> QIcon:
    """Create a crisp sun/moon split desktop wallpaper icon for window & tray.

    `segment` 会在右下角点一个时段色环（托盘图标用），`dimmed` 用于"已暂停"状态。
    `tray=True` 只生成托盘会用到的小尺寸，省掉大半渲染。
    """
    icon = QIcon()
    for size in _TRAY_SIZES if tray else _APP_SIZES:
        icon.addPixmap(_render_icon(size, segment, dimmed))
    return icon


def save_app_icon_png(size: int, path: str) -> bool:
    """把应用图标以指定尺寸存成 PNG。

    install.sh 用它生成 hicolor 下的多尺寸图标——复用同一份绘制代码，
    避免"安装的图标"和"进程内画的图标"变成两套各自维护的图形。
    """
    return _render_icon(size, None, False).save(path, "PNG")


def create_split_pixmap(
    day_path: Path | None,
    night_path: Path | None,
    width: int = 128,
    height: int = 72,
    radius: float = 8.0,
) -> QPixmap:
    """Render a WinDynamicDesktop-style diagonal day/night split thumbnail."""
    day_pm = _load_cropped_pixmap(day_path, width, height)
    night_pm = _load_cropped_pixmap(night_path, width, height)
    return create_split_pixmap_from(day_pm, night_pm, width, height, radius)


def create_split_pixmap_from(
    day_pm: QPixmap | None,
    night_pm: QPixmap | None,
    width: int = 128,
    height: int = 72,
    radius: float = 8.0,
) -> QPixmap:
    """用已经解码好的两张小图拼出对角分割缩略图。

    解码很贵（单张 4K JPEG 约 100ms），这里只做贴图，因此可以放心在
    工作线程解码、主线程合成。
    """
    canvas = QPixmap(width, height)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, width, height), radius, radius)
    painter.setClipPath(clip)

    if day_pm is not None:
        painter.drawPixmap(0, 0, day_pm)
    else:
        grad = QLinearGradient(0, 0, width, height)
        grad.setColorAt(0.0, QColor("#38bdf8"))
        grad.setColorAt(1.0, QColor("#fbbf24"))
        painter.fillRect(0, 0, width, height, grad)

    night_poly = QPolygonF(
        [
            QPointF(width * 0.58, 0),
            QPointF(width, 0),
            QPointF(width, height),
            QPointF(width * 0.42, height),
        ]
    )
    night_clip = QPainterPath()
    night_clip.addPolygon(night_poly)
    painter.save()
    painter.setClipPath(clip.intersected(night_clip))
    if night_pm is not None:
        painter.drawPixmap(0, 0, night_pm)
    else:
        grad = QLinearGradient(width * 0.4, 0, width, height)
        grad.setColorAt(0.0, QColor("#312e81"))
        grad.setColorAt(1.0, QColor("#0f172a"))
        painter.fillRect(0, 0, width, height, grad)
    painter.restore()

    # Crisp divider line
    painter.setPen(QPen(theme.qcolor("thumb_divider"), 1.4))
    painter.drawLine(QPointF(width * 0.58, 0), QPointF(width * 0.42, height))

    # Subtle outer border
    painter.setClipping(False)
    painter.setPen(QPen(theme.qcolor("thumb_border"), 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(0.5, 0.5, width - 1, height - 1), radius, radius)

    painter.end()
    return canvas


def _load_cropped_pixmap(path: Path | None, width: int, height: int) -> QPixmap | None:
    """按目标尺寸居中等比裁剪。

    实际解码走 imagecache：它用 QImageReader 在解码阶段就缩放，
    避免把每张 4K JPEG 全量解码后再缩——那是时间线卡顿的根源。
    """
    return imagecache.load_thumb(path, width, height)


class WallpaperPreviewCanvas(QWidget):
    """Smooth rounded 16:9 wallpaper preview canvas with bottom caption overlay."""

    # 预览按这个尺寸解码：足够清晰，又比整张 4K 原图便宜得多（且可缓存）。
    _PREVIEW_W = 1280
    _PREVIEW_H = 720

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmap: QPixmap | None = None
        self._badge_text: str = ""
        self._badge_segment: str = ""
        self._badge_color: QColor = QColor("#38bdf8")
        self._caption_text: str = tr("gui.preview.placeholder")
        self.setMinimumSize(460, 260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_preview(
        self,
        image_path: Path | None,
        segment: str | None = None,
        caption: str = "",
    ) -> None:
        if image_path is not None and image_path.is_file():
            # 按显示尺寸解码（缓存），绝不整张 4K 原图抱在内存里反复重采样。
            self._pixmap = imagecache.load_thumb(image_path, self._PREVIEW_W, self._PREVIEW_H)
        else:
            self._pixmap = None

        if segment and segment in SEGMENT_COLORS:
            self._badge_segment = segment
            self._badge_text = segment_label(segment)
            self._badge_color = QColor(SEGMENT_COLORS[segment])
        else:
            self._badge_segment = ""
            self._badge_text = ""
        self._caption_text = caption
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        rect = QRectF(self.rect().adjusted(2, 2, -2, -2))
        clip = QPainterPath()
        clip.addRoundedRect(rect, 12.0, 12.0)
        painter.setClipPath(clip)

        if self._pixmap is not None:
            target_size = QSize(int(rect.width()), int(rect.height()))
            scaled = self._pixmap.scaled(
                target_size,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - target_size.width()) // 2)
            sy = max(0, (scaled.height() - target_size.height()) // 2)
            painter.drawPixmap(
                QRect(int(rect.x()), int(rect.y()), target_size.width(), target_size.height()),
                scaled,
                QRect(sx, sy, target_size.width(), target_size.height()),
            )
        else:
            bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
            bg.setColorAt(0.0, QColor("#1e293b"))
            bg.setColorAt(1.0, QColor("#0f172a"))
            painter.fillRect(rect, bg)

            painter.setPen(QColor("#cbd5e1"))
            font = painter.font()
            font.setPointSize(11)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._caption_text)

        # Bottom translucent caption scrim when an image is displayed
        if self._pixmap is not None and (self._badge_text or self._caption_text):
            scrim_h = 44.0
            scrim_rect = QRectF(rect.x(), rect.bottom() - scrim_h, rect.width(), scrim_h)
            scrim_grad = QLinearGradient(scrim_rect.topLeft(), scrim_rect.bottomLeft())
            scrim_grad.setColorAt(0.0, QColor(0, 0, 0, 0))
            scrim_grad.setColorAt(1.0, QColor(0, 0, 0, 185))
            painter.fillRect(scrim_rect, scrim_grad)

            x_cursor = rect.x() + 14.0
            y_center = rect.bottom() - 20.0

            if self._badge_text:
                badge_font = QFont(painter.font())
                badge_font.setPointSize(9)
                badge_font.setBold(True)
                painter.setFont(badge_font)
                fm = painter.fontMetrics()
                tw = fm.horizontalAdvance(self._badge_text)
                pill = QRectF(x_cursor, y_center - 11.0, tw + 16.0, 22.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(self._badge_color)
                painter.drawRoundedRect(pill, 11.0, 11.0)
                dark_text = self._badge_segment in ("sunrise", "day")
                painter.setPen(QColor("#0f172a") if dark_text else QColor("#ffffff"))
                painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, self._badge_text)
                x_cursor = pill.right() + 10.0

            if self._caption_text:
                cap_font = QFont(painter.font())
                cap_font.setPointSize(9)
                cap_font.setBold(False)
                painter.setFont(cap_font)
                painter.setPen(QColor(248, 250, 252, 235))
                cap_rect = QRectF(x_cursor, y_center - 11.0, rect.right() - x_cursor - 12.0, 22.0)
                elided = painter.fontMetrics().elidedText(
                    self._caption_text,
                    Qt.TextElideMode.ElideRight,
                    int(cap_rect.width()),
                )
                painter.drawText(
                    cap_rect,
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    elided,
                )

        painter.setClipping(False)
        painter.setPen(QPen(theme.qcolor("preview_border"), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 12.0, 12.0)
        painter.end()


class TimelineSliceButton(QPushButton):
    """Compact clickable thumbnail tile representing one time slice in the 24h schedule."""

    slice_selected = pyqtSignal(int)

    def __init__(
        self,
        index: int,
        entry: dict[str, Any],
        parent: QWidget | None = None,
        thumbnail: QPixmap | None = None,
    ) -> None:
        super().__init__(parent)
        self.index = index
        self.entry = entry
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(108, 96)

        segment = str(entry.get("segment", "day"))
        seg_label = segment_label(segment)
        self._segment = segment
        self._is_current = bool(entry.get("is_current", False))
        start_hhmm = format_iso_hhmm(entry.get("start"))
        end_hhmm = format_iso_hhmm(entry.get("end"))
        is_current = self._is_current

        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.setSpacing(3)

        self._thumb_label = QLabel()
        self._thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._thumb_label.setFixedSize(96, 54)
        self._thumb_label.setText(f"#{entry.get('image_id', '?')}")
        layout.addWidget(self._thumb_label)
        if thumbnail is not None:
            self.set_thumbnail(thumbnail)

        time_label = QLabel(f"{start_hhmm}–{end_hhmm}")
        time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = time_label.font()
        font.setPointSize(8)
        font.setBold(is_current)
        time_label.setFont(font)
        layout.addWidget(time_label)

        tag_text = f"● {seg_label}" if is_current else seg_label
        self._seg_label = QLabel(tag_text)
        self._seg_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._seg_label)

        self.refresh_theme()
        self.setToolTip(
            f"{seg_label} | {start_hhmm} ~ {end_hhmm}\n{entry.get('image_filename', '')}"
        )
        self.clicked.connect(lambda: self.slice_selected.emit(self.index))

    def refresh_theme(self) -> None:
        c = theme.colors()
        seg_color = c.get(f"segment_{self._segment}", c["text"])
        self._seg_label.setStyleSheet(
            f"color: {seg_color}; font-size: 10px; font-weight: 600;"
        )
        border_color = seg_color if self._is_current else c["border"]
        self.setStyleSheet(
            f"""
            TimelineSliceButton {{
                border: 1.5px solid {border_color};
                border-radius: 8px;
                padding: 0px;
                background: palette(base);
            }}
            TimelineSliceButton:hover {{ border-color: {seg_color}; }}
            TimelineSliceButton:checked {{
                border: 2px solid {seg_color};
                background: palette(alternate-base);
            }}
            """
        )

    def set_thumbnail(self, pixmap: QPixmap) -> None:
        self._thumb_label.setText("")
        self._thumb_label.setPixmap(pixmap)


class TimelineStripWidget(QFrame):
    """Horizontally scrollable 24-hour wallpaper transition filmstrip."""

    slice_selected = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._buttons: list[TimelineSliceButton] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setFixedHeight(114)

        self._container = QWidget()
        self._row = QHBoxLayout(self._container)
        self._row.setContentsMargins(2, 2, 2, 2)
        self._row.setSpacing(6)
        self._row.addStretch(1)

        self._scroll.setWidget(self._container)
        outer.addWidget(self._scroll)

    def set_timeline(self, entries: list[dict[str, Any]]) -> int:
        for btn in self._buttons:
            btn.setParent(None)
            btn.deleteLater()
        self._buttons.clear()

        while self._row.count():
            item = self._row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        current_index = 0
        for idx, entry in enumerate(entries):
            btn = TimelineSliceButton(idx, entry, self._container)
            btn.slice_selected.connect(self._on_clicked)
            self._row.addWidget(btn)
            self._buttons.append(btn)
            if entry.get("is_current"):
                current_index = idx
        self._row.addStretch(1)

        # 命中缓存的立刻贴上（微秒级），未命中的留给调用方异步补齐。
        for button in self._buttons:
            raw = button.entry.get("image_path")
            if raw:
                hit = imagecache.peek(Path(raw), 96, 54)
                if hit is not None:
                    button.set_thumbnail(hit)

        if self._buttons:
            self.select_index(current_index, emit=False)
        return current_index

    def select_index(self, index: int, emit: bool = False) -> None:
        if not (0 <= index < len(self._buttons)):
            return
        for idx, btn in enumerate(self._buttons):
            btn.setChecked(idx == index)
        self._scroll.ensureWidgetVisible(self._buttons[index], 30, 0)
        if emit:
            self.slice_selected.emit(index)

    def thumbnail_jobs(self, width: int = 96, height: int = 54) -> list[tuple[int, Path, int, int]]:
        """还需要解码的 (下标, 路径, 宽, 高)。

        解码必须离开主线程：单张 4K JPEG 即使走 DCT 缩放也要 ~100ms，
        16 格同步解码会让窗口硬卡 1.5 秒。线程里只能产出 QImage。
        """
        jobs: list[tuple[int, Path, int, int]] = []
        for button in self._buttons:
            raw = button.entry.get("image_path")
            if not raw:
                continue
            path = Path(raw)
            if imagecache.peek(path, width, height) is not None:
                continue  # 已经在缓存里并贴好了
            jobs.append((button.index, path, width, height))
        return jobs

    def count(self) -> int:
        return len(self._buttons)

    def apply_thumbnail(self, index: int, pixmap: QPixmap) -> None:
        if 0 <= index < len(self._buttons):
            self._buttons[index].set_thumbnail(pixmap)

    def _on_clicked(self, index: int) -> None:
        self.select_index(index, emit=True)


class ThemeListItemWidget(QWidget):
    """Rich list item card showing a diagonal day/night split thumbnail and metadata."""

    def __init__(self, entry: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry

        root = QHBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(10)

        self._thumb = QLabel()
        self._thumb.setFixedSize(96, 54)
        self._thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self._thumb)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(3)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)

        self._name_label = QLabel()
        name_font = self._name_label.font()
        name_font.setBold(True)
        name_font.setPointSize(10)
        self._name_label.setFont(name_font)
        self._name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top_row.addWidget(self._name_label, 1)

        self._badge_label = QLabel()
        self._badge_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top_row.addWidget(self._badge_label)
        text_col.addLayout(top_row)

        self._meta_label = QLabel()
        self._meta_label.setStyleSheet("font-size: 11px; color: palette(placeholder-text);")
        self._meta_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text_col.addWidget(self._meta_label)

        self._sub_label = QLabel()
        self._sub_label.setStyleSheet("font-size: 10px; color: palette(placeholder-text);")
        self._sub_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text_col.addWidget(self._sub_label)

        root.addLayout(text_col, 1)
        self.update_entry(entry)

    def set_split_pixmap(self, pixmap: QPixmap) -> None:
        self._thumb.setPixmap(pixmap)

    def set_split_images(self, day_pm: QPixmap | None, night_pm: QPixmap | None) -> None:
        self._thumb.setPixmap(
            create_split_pixmap_from(day_pm, night_pm, width=96, height=54, radius=7.0)
        )

    def update_entry(self, entry: Any) -> None:
        self.entry = entry
        # 先画占位渐变，真正的日夜拼图由主窗口在工作线程里解码后补上。
        self._thumb.setPixmap(
            create_split_pixmap_from(None, None, width=96, height=54, radius=7.0)
        )
        self._name_label.setText(entry.display_name or entry.name)

        c = theme.colors()
        if entry.error:
            self._badge_label.setText(tr("gui.badge.error"))
            self._badge_label.setStyleSheet(
                f"background: {c['badge_error_bg']}; color: {c['badge_error_fg']}; "
                "border-radius: 8px; padding: 1px 7px; font-size: 10px; font-weight: 600;"
            )
            self._badge_label.setVisible(True)
            self._meta_label.setText(tr("gui.meta.unparsable"))
            self._sub_label.setText(entry.error[:60])
        else:
            if entry.is_active:
                self._badge_label.setText(tr("gui.badge.current"))
                self._badge_label.setStyleSheet(
                    f"background: {c['badge_current_bg']}; color: {c['badge_current_fg']}; "
                    "border-radius: 8px; padding: 1px 7px; font-size: 10px; font-weight: 600;"
                )
                self._badge_label.setVisible(True)
            elif not entry.in_library:
                self._badge_label.setText(tr("gui.badge.external"))
                self._badge_label.setStyleSheet(
                    f"background: {c['badge_external_bg']}; color: {c['badge_external_fg']}; "
                    "border-radius: 8px; padding: 1px 7px; font-size: 10px; font-weight: 600;"
                )
                self._badge_label.setVisible(True)
            else:
                self._badge_label.setVisible(False)

            if entry.info_payload is not None:
                seg_text = (
                    tr("gui.meta.four_segments")
                    if entry.four_segments
                    else tr("gui.meta.two_segments")
                )
                self._meta_label.setText(seg_text)
                self._sub_label.setText(entry.credits or entry.path.name)
            else:
                self._meta_label.setText(tr("gui.meta.click_to_load"))
                self._sub_label.setText(entry.path.name)

    def refresh_theme(self) -> None:
        self.update_entry(self.entry)


class SolarSummaryBar(QFrame):
    """Compact pill bar showing key solar timestamps for the selected date."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(8)

        self._items: dict[str, QLabel] = {}
        self._field_labels: dict[str, QLabel] = {}
        fields = [
            ("dawn", "gui.solar.dawn", "solar_dawn"),
            ("sunrise", "gui.solar.sunrise", "solar_sunrise"),
            ("golden_hour_end", "gui.solar.golden_hour_end", "solar_golden_end"),
            ("solar_noon", "gui.solar.solar_noon", "solar_noon"),
            ("golden_hour", "gui.solar.golden_hour", "solar_golden_hour"),
            ("sunset", "gui.solar.sunset", "solar_sunset"),
            ("dusk", "gui.solar.dusk", "solar_dusk"),
        ]
        for key, title_key, _color_key in fields:
            cell = QVBoxLayout()
            cell.setContentsMargins(2, 0, 2, 0)
            cell.setSpacing(1)
            t_lbl = QLabel(tr(title_key))
            t_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v_lbl = QLabel("--:--")
            v_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v_lbl.setStyleSheet("font-size: 12px; font-weight: 600;")
            cell.addWidget(t_lbl)
            cell.addWidget(v_lbl)
            layout.addLayout(cell, 1)
            self._items[key] = v_lbl
            self._field_labels[key] = t_lbl

        self._polar_banner = QLabel()
        self._polar_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._polar_banner.setVisible(False)
        layout.addWidget(self._polar_banner)
        self.refresh_theme()

    def refresh_theme(self) -> None:
        c = theme.colors()
        self.setStyleSheet(
            f"""
            SolarSummaryBar {{
                border: 1px solid {c['border']};
                border-radius: 8px;
                background: palette(base);
            }}
            """
        )
        for key, color_key in (
            ("dawn", "solar_dawn"),
            ("sunrise", "solar_sunrise"),
            ("golden_hour_end", "solar_golden_end"),
            ("solar_noon", "solar_noon"),
            ("golden_hour", "solar_golden_hour"),
            ("sunset", "solar_sunset"),
            ("dusk", "solar_dusk"),
        ):
            self._field_labels[key].setStyleSheet(
                f"color: {c[color_key]}; font-size: 10px; font-weight: 600;"
            )
        self._polar_banner.setStyleSheet(
            f"font-weight: 600; color: {c['polar_banner']};"
        )

    def update_solar(self, solar: dict[str, Any] | None) -> None:
        if not solar:
            self._polar_banner.setVisible(False)
            for lbl in self._items.values():
                lbl.setText("--:--")
                lbl.setVisible(True)
            return

        polar = str(solar.get("polar_state", "normal"))
        if polar == "polar_day":
            self._polar_banner.setText(tr("gui.solar.polar_day"))
            self._polar_banner.setVisible(True)
        elif polar == "polar_night":
            self._polar_banner.setText(tr("gui.solar.polar_night"))
            self._polar_banner.setVisible(True)
        else:
            self._polar_banner.setVisible(False)

        for key, lbl in self._items.items():
            lbl.setText(format_iso_hhmm(solar.get(key)))
