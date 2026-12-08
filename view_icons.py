"""Toolbar icons for the MDI view modes, drawn in code (no image files needed)."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

_OUTLINE = QColor("#3c3c3c")
_TITLE = QColor("#3a78c2")
_BODY = QColor("#ffffff")
_TAB = QColor("#d9d9d9")

_SIZES = (16, 24, 32, 48)


def _window(p: QPainter, rect: QRectF, unit: float) -> None:
    """A small window: white body with a blue title bar."""
    p.setPen(QPen(_OUTLINE, unit))
    p.setBrush(_BODY)
    p.drawRect(rect)
    title = QRectF(rect.left(), rect.top(), rect.width(), max(rect.height() * 0.22, 2 * unit))
    p.setBrush(_TITLE)
    p.drawRect(title)


def _make_icon(draw) -> QIcon:
    icon = QIcon()
    for size in _SIZES:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(size / 32, size / 32)  # draw in a 32 x 32 coordinate system
        draw(p, 32 / size)  # line width of about one device pixel
        p.end()
        icon.addPixmap(pixmap)
    return icon


def cascade_icon() -> QIcon:
    def draw(p: QPainter, unit: float) -> None:
        for i in range(3):
            _window(p, QRectF(3 + i * 6, 3 + i * 6, 17, 14), unit)
    return _make_icon(draw)


def tile_icon() -> QIcon:
    def draw(p: QPainter, unit: float) -> None:
        for x in (3, 17):
            for y in (3, 17):
                _window(p, QRectF(x, y, 12, 12), unit)
    return _make_icon(draw)


def tabbed_icon() -> QIcon:
    def draw(p: QPainter, unit: float) -> None:
        _window(p, QRectF(3, 3, 26, 20), unit)
        # Sheet tabs at the bottom, the first one is the active tab.
        p.setPen(QPen(_OUTLINE, unit))
        for i, x in enumerate((3, 12, 21)):
            p.setBrush(_BODY if i == 0 else _TAB)
            p.drawRect(QRectF(x, 23, 8, 6))
    return _make_icon(draw)


# ------------------------------------------------------------ plot toolbar icons
def _magnifier(p: QPainter, unit: float, plus: bool) -> None:
    p.setPen(QPen(_OUTLINE, 3, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(19, 19), QPointF(28, 28))  # handle
    p.setPen(QPen(_OUTLINE, 2.2))
    p.setBrush(_BODY)
    p.drawEllipse(QRectF(3, 3, 18, 18))
    p.setPen(QPen(_TITLE, 2.6, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(7.5, 12), QPointF(16.5, 12))
    if plus:
        p.drawLine(QPointF(12, 7.5), QPointF(12, 16.5))


def zoom_in_icon() -> QIcon:
    return _make_icon(lambda p, unit: _magnifier(p, unit, True))


def zoom_out_icon() -> QIcon:
    return _make_icon(lambda p, unit: _magnifier(p, unit, False))


def pan_icon() -> QIcon:
    """Four arrows: move the view."""
    def draw(p: QPainter, unit: float) -> None:
        p.setPen(QPen(_OUTLINE, 2.2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(16, 6), QPointF(16, 26))
        p.drawLine(QPointF(6, 16), QPointF(26, 16))
        p.setPen(Qt.NoPen)
        p.setBrush(_TITLE)
        for tip, a, b in (((16, 1), (11, 8), (21, 8)), ((16, 31), (11, 24), (21, 24)),
                          ((1, 16), (8, 11), (8, 21)), ((31, 16), (24, 11), (24, 21))):
            p.drawPolygon(QPolygonF([QPointF(*tip), QPointF(*a), QPointF(*b)]))
    return _make_icon(draw)


def copy_icon() -> QIcon:
    """Two overlapping pages."""
    def draw(p: QPainter, unit: float) -> None:
        p.setPen(QPen(_OUTLINE, 1.6))
        for x, y in ((4, 3), (12, 11)):
            p.setBrush(_BODY)
            p.drawRect(QRectF(x, y, 15, 18))
            p.setPen(QPen(_TITLE, 1.6))
            for k in range(3):
                p.drawLine(QPointF(x + 3, y + 5 + 4 * k), QPointF(x + 12, y + 5 + 4 * k))
            p.setPen(QPen(_OUTLINE, 1.6))
    return _make_icon(draw)


def reset_view_icon() -> QIcon:
    """A house: back to the full view."""
    def draw(p: QPainter, unit: float) -> None:
        p.setPen(QPen(_OUTLINE, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(_BODY)
        p.drawPolygon(QPolygonF([QPointF(7, 15), QPointF(7, 28), QPointF(25, 28), QPointF(25, 15)]))
        p.setBrush(_TITLE)
        roof = QPainterPath()
        roof.moveTo(3, 16)
        roof.lineTo(16, 4)
        roof.lineTo(29, 16)
        p.setBrush(Qt.NoBrush)
        p.drawPath(roof)
        p.setBrush(_TITLE)
        p.drawRect(QRectF(13.5, 19, 5, 9))
    return _make_icon(draw)


def spectra_icon() -> QIcon:
    """Graphics > Spectra: black axes left and bottom with three colored spectra."""
    def draw(p: QPainter, unit: float) -> None:
        for color, points in (
            ("#1f77b4", ((7, 22), (11, 19), (14, 20), (18, 9), (21, 7), (24, 12), (29, 16))),
            ("#ff7f0e", ((7, 25), (11, 22), (14, 23), (18, 13), (21, 11), (24, 16), (29, 20))),
            ("#2ca02c", ((7, 27.5), (11, 25), (14, 26), (18, 18), (21, 16), (24, 20), (29, 23.5))),
        ):
            path = QPainterPath()
            path.moveTo(*points[0])
            # Smooth curve through the points (quadratic segments via the midpoints).
            for (x0, y0), (x1, y1) in zip(points[1:-1], points[2:]):
                path.quadTo(x0, y0, (x0 + x1) / 2, (y0 + y1) / 2)
            path.lineTo(*points[-1])
            p.setPen(QPen(QColor(color), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        p.setPen(QPen(QColor("black"), 2.4, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))
        p.drawPolyline(QPolygonF([QPointF(4, 2), QPointF(4, 29), QPointF(31, 29)]))
    return _make_icon(draw)


def _draw_table(p: QPainter, unit: float, left: float, top: float, right: float, bottom: float) -> None:
    """Table with a blue header row, a Sample ID column and spectra cells."""
    col_x = (left, left + (right - left) * 0.31, left + (right - left) * 0.65, right)
    row_y = [top + (bottom - top) * k / 4 for k in range(5)]
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#EED9A8"))  # Sample ID column (color of the group in the table)
    p.drawRect(QRectF(left, row_y[1], col_x[1] - left, bottom - row_y[1]))
    p.setBrush(QColor("#D3E6FA"))  # spectra cells
    p.drawRect(QRectF(col_x[1], row_y[1], right - col_x[1], bottom - row_y[1]))
    p.setBrush(_TITLE)             # header row
    p.drawRect(QRectF(left, top, right - left, row_y[1] - top))
    p.setPen(QPen(_OUTLINE, max(unit, 1.0)))
    p.setBrush(Qt.NoBrush)
    for y in row_y[2:-1]:
        p.drawLine(QPointF(left, y), QPointF(right, y))
    for x in col_x[1:-1]:
        p.drawLine(QPointF(x, top), QPointF(x, bottom))
    p.setPen(QPen(_OUTLINE, 1.6))
    p.drawRect(QRectF(left, top, right - left, bottom - top))


def import_data_icon() -> QIcon:
    """Import Data Set: a green arrow pointing into a table."""
    def draw(p: QPainter, unit: float) -> None:
        _draw_table(p, unit, 9, 9, 31, 31)
        green = QColor("#2e9e3e")
        p.setPen(QPen(QColor("white"), 6, Qt.SolidLine, Qt.RoundCap))  # light halo over the table
        p.drawLine(QPointF(3, 3), QPointF(13, 13))
        p.setPen(QPen(green, 3.2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(3, 3), QPointF(12, 12))
        p.setPen(Qt.NoPen)
        p.setBrush(green)
        p.drawPolygon(QPolygonF([QPointF(18, 18), QPointF(7, 16), QPointF(16, 7)]))
    return _make_icon(draw)


def table_icon() -> QIcon:
    """Data set: a small table with a header row and a Sample ID column."""
    def draw(p: QPainter, unit: float) -> None:
        _draw_table(p, unit, 3, 4, 29, 28)
    return _make_icon(draw)

