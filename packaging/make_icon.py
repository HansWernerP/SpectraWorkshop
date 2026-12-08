"""Draws the program icon (a few NIR spectra) and saves it as .ico and .png.

Run once after changing the drawing:  python packaging/make_icon.py
"""

import math
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen

OUT = Path(__file__).resolve().parent.parent / "src" / "spectra_workshop" / "resources"
SIZES = [16, 24, 32, 48, 64, 128, 256]
COLORS = ["#1f77b4", "#d62728", "#2ca02c"]


def spectrum(x: float, shift: float) -> float:
    """A smooth NIR-like curve between 0 and 1 (x from 0 to 1)."""
    y = 0.25 + 0.35 * x
    for centre, width, height in ((0.30, 0.06, 0.30), (0.62, 0.05, 0.42), (0.85, 0.07, 0.25)):
        y += height * (1 + shift) * math.exp(-((x - centre) / width) ** 2)
    return y


def draw(size: int) -> QImage:
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 256
    rect = QRectF(8 * s, 8 * s, 240 * s, 240 * s)
    p.setPen(QPen(QColor("#2b4c7e"), max(1.0, 6 * s)))
    p.setBrush(QColor("#f4f7fb"))
    p.drawRoundedRect(rect, 40 * s, 40 * s)
    left, right, bottom, top = 34 * s, 222 * s, 214 * s, 44 * s
    for i, (color, shift) in enumerate(zip(COLORS, (0.0, -0.25, 0.25))):
        path = QPainterPath()
        for k in range(101):
            x = k / 100
            y = spectrum(x, shift) / 1.25 - 0.08 * i
            point = QPointF(left + x * (right - left), bottom - y * (bottom - top))
            path.moveTo(point) if k == 0 else path.lineTo(point)
        p.setPen(QPen(QColor(color), max(1.2, 11 * s), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
    p.end()
    return image


def main() -> None:
    app = QGuiApplication(sys.argv)  # noqa: F841 - needed for QPainter fonts/plugins
    OUT.mkdir(parents=True, exist_ok=True)
    draw(256).save(str(OUT / "spectra_workshop.png"))
    # Qt writes one size per .ico file; combine the PNG images into one ICO by hand.
    images = []
    for size in SIZES:
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.WriteOnly)
        draw(size).save(buffer, "PNG")
        images.append((size, bytes(data.data())))
    header = bytearray((0).to_bytes(2, "little") + (1).to_bytes(2, "little") + len(images).to_bytes(2, "little"))
    offset = 6 + 16 * len(images)
    entries, blobs = bytearray(), bytearray()
    for size, png in images:
        dim = 0 if size >= 256 else size
        entries += bytes([dim, dim, 0, 0]) + (1).to_bytes(2, "little") + (32).to_bytes(2, "little")
        entries += len(png).to_bytes(4, "little") + offset.to_bytes(4, "little")
        offset += len(png)
        blobs += png
    (OUT / "spectra_workshop.ico").write_bytes(bytes(header + entries + blobs))
    print("written to", OUT)


if __name__ == "__main__":
    main()
