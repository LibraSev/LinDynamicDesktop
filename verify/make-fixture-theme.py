#!/usr/bin/python3
"""生成一个合规的四段式 .ddw 测试主题。

这样验证脚本不依赖任何真实素材 —— 任何人 clone 下来都能直接跑：

    ./verify/make-fixture-theme.py /tmp/Fixture.ddw
    ./verify/make-fixture-theme.py /tmp/Synth.ddw --name Synth --display-name "Synth Theme"

生成的图片是真正可解码的 JPEG（带渐变与编号），所以 GUI 自检也能拿到非空预览，
而不是只测到"文件存在"。
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path


def _make_jpeg(path: Path, index: int, width: int, height: int) -> None:
    from PyQt6.QtCore import QRect, Qt
    from PyQt6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter

    image = QImage(width, height, QImage.Format.Format_RGB32)
    # 用编号偏移色相，让缩略图之间肉眼可区分（截图与人工检查都方便）
    hue_shift = (index * 23) % 360
    gradient = QLinearGradient(0, 0, width, height)
    gradient.setColorAt(0.0, QColor.fromHsv(hue_shift, 150, 220))
    gradient.setColorAt(1.0, QColor.fromHsv((hue_shift + 60) % 360, 190, 90))

    painter = QPainter(image)
    painter.fillRect(QRect(0, 0, width, height), gradient)
    painter.setPen(QColor(255, 255, 255, 220))
    font = QFont()
    font.setPointSize(max(10, height // 6))
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(
        QRect(0, 0, width, height),
        Qt.AlignmentFlag.AlignCenter,
        f"#{index}",
    )
    painter.end()

    if not image.save(str(path), "JPEG", 88):
        raise SystemExit(f"无法写入 {path}")


def build(
    output: Path,
    name: str,
    metadata_filename: str | None,
    display_name: str | None,
    width: int,
    height: int,
) -> None:
    # 16 张图：日出 4 / 白天 4 / 日落 4 / 夜晚 4
    layout = {
        "sunriseImageList": [1, 2, 3, 4],
        "dayImageList": [5, 6, 7, 8],
        "sunsetImageList": [9, 10, 11, 12],
        "nightImageList": [13, 14, 15, 16],
    }
    config: dict[str, object] = {
        "imageFilename": f"{name}_*.jpg",
        "imageCredits": "generated fixture",
        **layout,
    }
    if display_name:
        config["displayName"] = display_name

    output.parent.mkdir(parents=True, exist_ok=True)
    meta_name = metadata_filename or "theme.json"
    work_dir = output.parent / f".fixture-{name}"
    work_dir.mkdir(exist_ok=True)

    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(meta_name, json.dumps(config, indent=2, ensure_ascii=False))
        for index in range(1, 17):
            image_path = work_dir / f"{name}_{index}.jpg"
            _make_jpeg(image_path, index, width, height)
            archive.write(image_path, f"{name}_{index}.jpg")
            image_path.unlink()

    try:
        work_dir.rmdir()
    except OSError:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 .ddw 测试主题")
    parser.add_argument("output", type=Path, help="输出 .ddw 路径")
    parser.add_argument("--name", default=None, help="主题名（默认取文件名）")
    parser.add_argument(
        "--metadata",
        default="theme.json",
        help="元数据文件名；设为 auto 则用「主题名.json」（测试非标准命名兼容）",
    )
    parser.add_argument("--display-name", default=None, help="写入 displayName 字段")
    parser.add_argument("--width", type=int, default=480, help="每张图的宽度")
    parser.add_argument("--height", type=int, default=270, help="每张图的高度")
    args = parser.parse_args()

    # QFont / 字体排版需要 QGuiApplication；offscreen 下无需图形会话。
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtGui import QGuiApplication

    _app = QGuiApplication.instance() or QGuiApplication([sys.argv[0]])

    name = args.name or args.output.stem
    metadata = None if args.metadata == "auto" else args.metadata

    build(
        args.output,
        name=name,
        metadata_filename=metadata or f"{name}.json",
        display_name=args.display_name,
        width=args.width,
        height=args.height,
    )
    print(f"{args.output} ({name}, metadata={args.metadata})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
