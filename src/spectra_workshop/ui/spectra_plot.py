"""Graphics > Spectra: MDI window that draws the spectra of one or more data sets as lines."""

from __future__ import annotations

import math
import warnings

import numpy as np
import pandas as pd
import re
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPolygonF, QTransform
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QRubberBand, QVBoxLayout, QWidget

from spectra_workshop.core.column_types import ColumnType
from spectra_workshop.ui.data_window import DataWindow, format_number
from spectra_workshop.core.math_treatments import Step, apply_treatments, describe

# How the spectra are chosen in the settings dock.
MODE_ROW = "row"              # by row index (1-based)
MODE_SAMPLE_ID = "sample_id"  # by Sample ID / sample number
MODE_CATEGORY = "category:"   # prefix + name of a categorical column
MODE_DATE = "date:"           # prefix + name of a date/time column
MODE_REFERENCE = "reference:"  # prefix + name of a reference value column
# Column modes: (prefix, column group, text added to the name in the combo box)
COLUMN_MODES = [
    (MODE_CATEGORY, ColumnType.CATEGORY, ""),
    (MODE_DATE, ColumnType.DATETIME, "  (date)"),
    (MODE_REFERENCE, ColumnType.REFERENCE, "  (reference)"),
]

# How the spectra are colored.
COLOR_DATASET = "dataset"          # one color per data set
COLOR_CATEGORY = "category"        # one color per entry of the "Choose Spectra By" column
COLOR_CORRELATION = "correlation"  # gray spectra plus the correlation with a reference value
GRAY = "#9a9a9a"
CORRELATION_COLOR = "#e00000"
MIN_CORRELATION_SAMPLES = 3

EMPTY_KEY = "(empty)"
# At most 10 line colors, so they stay easy to tell apart. The first five differ
# strongly (blue, red, green, orange, purple); the next five lie in between.
PALETTE = [
    "#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd",
    "#17becf", "#8c564b", "#e377c2", "#bcbd22", "#1a1a6e",
]
# Gradient for dates and reference values: low = red ... high = violet.
GRADIENT = ["#d62728", "#ff7f0e", "#e6b800", "#2ca02c", "#17becf", "#1f77b4", "#6a3d9a"]
# Up to this many spectra every spectrum gets its own color and a legend entry;
# with more, values are grouped into ranges.
LEGEND_SPECTRA_MAX = 10
MAX_GROUPS = 10
LEGEND_MAX = 20
ANTIALIAS_MAX_LINES = 300


def entry_key(value) -> str:
    """Text key of a cell value: 12.0 -> '12', NaN -> '(empty)'."""
    if value is None or (isinstance(value, float) and math.isnan(value)) or value is pd.NA:
        return EMPTY_KEY
    if isinstance(value, (float, np.floating)) and float(value).is_integer():
        return str(int(value))
    text = str(value).strip()
    return text or EMPTY_KEY


def spectra_of(win: DataWindow) -> tuple[np.ndarray, np.ndarray] | None:
    """(x values, matrix rows x points) of a data set, None if it has no spectra."""
    cols = [i for i, t in enumerate(win.column_types) if t == ColumnType.SPECTRA]
    if not cols:
        return None
    x = np.array([float(str(win.df.columns[i]).strip()) for i in cols])
    block = win.df.iloc[:, cols]
    try:
        y = block.to_numpy(dtype=float, na_value=np.nan)
    except (TypeError, ValueError):
        y = block.apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    return x, y


def column_of_type(win: DataWindow, column_type: ColumnType) -> int | None:
    return next((i for i, t in enumerate(win.column_types) if t == column_type), None)


def correlation_spectrum(y: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Pearson correlation of every column of y (samples x points) with ref (samples)."""
    yc = y - y.mean(axis=0)
    rc = ref - ref.mean()
    with np.errstate(invalid="ignore", divide="ignore"):
        return (rc @ yc) / (np.sqrt((yc * yc).sum(axis=0)) * np.sqrt((rc * rc).sum()))


def gradient_color(t: float) -> QColor:
    """Color at position t (0..1) of GRADIENT."""
    t = min(max(float(t), 0.0), 1.0) * (len(GRADIENT) - 1)
    i = min(int(t), len(GRADIENT) - 2)
    a, b = QColor(GRADIENT[i]), QColor(GRADIENT[i + 1])
    f = t - i
    return QColor(round(a.red() + (b.red() - a.red()) * f), round(a.green() + (b.green() - a.green()) * f),
                  round(a.blue() + (b.blue() - a.blue()) * f))


_TZ_SUFFIX = r"\s*(Z|[+-]\d{2}:?\d{2})$"


def date_seconds(series: pd.Series) -> np.ndarray:
    """Date/time values as seconds (local time as written, time zone suffix ignored); NaN if empty."""
    if pd.api.types.is_datetime64_any_dtype(series):
        parsed = series.dt.tz_localize(None) if series.dt.tz is not None else series
    else:
        text = series.astype("string").str.strip().str.replace(_TZ_SUFFIX, "", regex=True)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            parsed = pd.to_datetime(text, errors="coerce", format="mixed", dayfirst=True)
    # Naive time stamps count as UTC here; the group labels are formatted the same way.
    return np.array([np.nan if pd.isna(ts) else pd.Timestamp(ts).timestamp() for ts in parsed], dtype=float)


# Group sizes for dates, in seconds.
_DATE_STEPS = [60, 300, 900, 1800, 3600, 2 * 3600, 3 * 3600, 6 * 3600, 12 * 3600,
               86400, 2 * 86400, 7 * 86400, 14 * 86400, 30 * 86400, 91 * 86400, 182 * 86400,
               365 * 86400, 2 * 365 * 86400, 5 * 365 * 86400, 10 * 365 * 86400]


class ValueGroups:
    """Ranges of equal width over the values; each range gets a color of the gradient."""

    def __init__(self, start: float, step: float, count: int, labels: list[str]) -> None:
        self.start, self.step, self.count, self.labels = start, step, count, labels
        self.colors = [gradient_color(i / (count - 1) if count > 1 else 0.5) for i in range(count)]

    def index_of(self, value: float) -> int | None:
        if not np.isfinite(value):
            return None
        return min(max(int(math.floor((value - self.start) / self.step)), 0), self.count - 1)

    def color_of(self, value: float) -> QColor:
        i = self.index_of(value)
        return QColor(GRAY) if i is None else self.colors[i]

    def legend(self, values: np.ndarray) -> list[tuple[str, QColor]]:
        counts = [0] * self.count
        empty = 0
        for v in values:
            i = self.index_of(v)
            if i is None:
                empty += 1
            else:
                counts[i] += 1
        legend = [(f"{self.labels[i]}  ({counts[i]})", self.colors[i]) for i in range(self.count) if counts[i]]
        if empty:
            legend.append((f"{EMPTY_KEY}  ({empty})", QColor(GRAY)))
        return legend


def value_groups(values: np.ndarray, is_date: bool) -> ValueGroups:
    """Split the range of the values into at most MAX_GROUPS ranges with round borders."""
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return ValueGroups(0.0, 1.0, 1, ["-"])
    lo, hi = float(finite.min()), float(finite.max())
    span = hi - lo
    target = 7  # about this many groups
    if is_date:
        step = next((st for st in _DATE_STEPS if st >= span / target), _DATE_STEPS[-1])
        if step >= 86400:  # whole days: borders at midnight
            start = math.floor(lo / 86400) * 86400
            fmt = "%d.%m.%Y"
        else:
            start = math.floor(lo / step) * step
            fmt = "%d.%m.%Y %H:%M"
        decimals = 0
    else:
        m = 1
        if span <= 0:
            step = 1.0 if lo == 0 else 10 ** math.floor(math.log10(abs(lo)))
        else:
            raw = span / target
            mag = 10 ** math.floor(math.log10(raw))
            m = next(m for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
            step = m * mag
        start = math.floor(lo / step + 1e-9) * step
        decimals = max(0, -math.floor(math.log10(step) + 1e-9) + (1 if m == 2.5 else 0))
    # The highest value may lie on the upper border of the last range (index_of clamps it).
    count = max(1, min(int(math.ceil((hi - start) / step - 1e-9)), MAX_GROUPS))
    if start + count * step < hi:  # too many groups for MAX_GROUPS: widen them
        step = (hi - start) / count * (1 + 1e-9)
    labels = []
    for i in range(count):
        a, b = start + i * step, start + (i + 1) * step
        if is_date:
            ta = pd.Timestamp(a, unit="s").strftime(fmt)
            tb = pd.Timestamp(b - (86400 if step >= 86400 else 0), unit="s").strftime(fmt)
            labels.append(ta if ta == tb else f"{ta} - {tb}")
        else:
            labels.append(f"{a:.{decimals}f} - {b:.{decimals}f}")
    return ValueGroups(start, step, count, labels)


def nice_ticks(lo: float, hi: float, count: int = 6) -> tuple[list[float], int]:
    """Round tick positions between lo and hi, and the decimals to show them with."""
    span = hi - lo
    if not math.isfinite(span) or span <= 0:
        return [lo], 2
    raw = span / max(count, 1)
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if step >= raw:
            break
    decimals = max(0, -math.floor(math.log10(step) + 1e-9) + (1 if m == 2.5 else 0))
    first = math.ceil(lo / step - 1e-9) * step
    ticks = []
    value = first
    while value <= hi + step * 1e-9:
        ticks.append(value)
        value += step
    return ticks, decimals


CLICK_TOLERANCE = 6  # pixels between the mouse and a line that still count as a hit
DRAG_MIN = 5         # pixels the mouse must move before a press becomes a rectangle
ZOOM_STEP = 1.25     # zoom factor of the toolbar buttons and of one mouse wheel step
IMAGE_FILTERS = {
    ".png": "PNG Image (*.png)",
    ".jpg": "JPEG Image (*.jpg *.jpeg)",
    ".bmp": "Bitmap Image (*.bmp)",
}


class SpectraPlot(QWidget):
    """Line plot drawn with QPainter.

    Drag a rectangle to zoom, double-click to show all. Click a line to select its sample;
    Shift+drag selects the samples whose lines run through the rectangle (Ctrl adds).
    """

    line_clicked = Signal(object, bool)   # tag of the line (None = empty space), add to selection
    lines_in_rect = Signal(list, bool)    # tags of the lines in the rectangle, add to selection

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(300, 200)
        self.setMouseTracking(False)
        self.setToolTip("Click a spectrum to select its sample (Ctrl+click adds)\n"
                        "Drag a rectangle to zoom in, double-click to show all spectra\n"
                        "Ctrl+mouse wheel zooms in and out at the mouse position\n"
                        "Shift+drag a rectangle to select the spectra in it (Ctrl+Shift adds)\n"
                        "Drag with the middle mouse button (or in Pan mode) to move the view")
        self._lines: list[tuple[QPolygonF, QColor]] = []
        self._arrays: list[tuple[np.ndarray, np.ndarray]] = []  # finite x, y of every line
        self._tags: list = []                                  # e.g. (data set, row) of every line
        self._selected = np.zeros(0, dtype=bool)
        self._legend: list[tuple[str, QColor]] = []
        self._overlay: tuple[QPolygonF, QColor] | None = None  # e.g. correlation, y from -1 to 1
        self._data_range: tuple[float, float, float, float] | None = None  # x0, x1, y0, y1
        self._view: tuple[float, float, float, float] | None = None       # zoomed range
        self._reversed_x = False
        self._message = "No spectra to show"
        self._rubber = QRubberBand(QRubberBand.Rectangle, self)
        self._drag_start = None
        self._dragging = False
        self._press_modifiers = Qt.NoModifier
        self.pan_mode = False   # left drag moves the view instead of zooming
        self._pan = None        # (start position, range at the start) while moving the view

    def sizeHint(self) -> QSize:
        return QSize(700, 450)

    def set_lines(self, lines, legend, reversed_x: bool, message: str = "No spectra to show",
                  overlay=None) -> None:
        """lines: list of (x array, y array, QColor, tag); legend: list of (text, QColor).

        overlay: (x array, r array, QColor) drawn on a second y axis (right, -1 to 1), or None.
        """
        self._overlay = None
        if overlay is not None:
            ox, oy, ocolor = overlay
            ok = np.isfinite(ox) & np.isfinite(oy)
            if ok.any():
                self._overlay = (QPolygonF([QPointF(a, b) for a, b in zip(ox[ok].tolist(), oy[ok].tolist())]),
                                 ocolor)
        self._lines = []
        self._arrays = []
        self._tags = []
        xmin = ymin = math.inf
        xmax = ymax = -math.inf
        for x, y, color, tag in lines:
            ok = np.isfinite(x) & np.isfinite(y)
            if not ok.any():
                continue
            xs, ys = x[ok], y[ok]
            self._arrays.append((xs, ys))
            self._tags.append(tag)
            xmin, xmax = min(xmin, xs.min()), max(xmax, xs.max())
            ymin, ymax = min(ymin, ys.min()), max(ymax, ys.max())
            self._lines.append((QPolygonF([QPointF(a, b) for a, b in zip(xs.tolist(), ys.tolist())]), color))
        if self._lines:
            if xmax == xmin:
                xmin, xmax = xmin - 1, xmax + 1
            pad = (ymax - ymin) * 0.05 or abs(ymax) * 0.05 or 1.0
            new_range = (float(xmin), float(xmax), float(ymin - pad), float(ymax + pad))
        else:
            new_range = None
        if new_range != self._data_range:
            self._view = None  # other data: show everything again
        self._data_range = new_range
        self._legend = legend if len(legend) <= LEGEND_MAX else legend[:LEGEND_MAX] + [("...", QColor("gray"))]
        self._selected = np.zeros(len(self._lines), dtype=bool)
        self._reversed_x = reversed_x
        self._message = message
        self.update()

    def set_selected(self, is_selected) -> None:
        """is_selected(tag) -> bool: selected lines are drawn on top and wider."""
        self._selected = np.array([bool(is_selected(t)) for t in self._tags], dtype=bool)
        self.update()

    # ---------------------------------------------------------------- geometry
    def _range(self):
        return self._view or self._data_range

    def _plot_rect(self) -> QRect:
        fm = QFontMetrics(self.font())
        rng = self._range()
        left = 50
        if rng is not None:
            ticks, dec = nice_ticks(rng[2], rng[3])
            left = max(fm.horizontalAdvance(f"{t:.{dec}f}") for t in ticks) + 14
        right = fm.horizontalAdvance("-0.5") + 16 if self._overlay is not None else 18
        return QRect(left, 12, max(self.width() - left - right, 10), max(self.height() - fm.height() - 30, 10))

    def _transform(self, rect: QRect) -> QTransform:
        x0, x1, y0, y1 = self._range()
        if self._reversed_x:
            x0, x1 = x1, x0
        sx = rect.width() / (x1 - x0)
        sy = -rect.height() / (y1 - y0)
        return QTransform(sx, 0, 0, sy, rect.left() - x0 * sx, rect.bottom() - y0 * sy)

    # ------------------------------------------------------------------ paint
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), self.palette().window())
        rect = self._plot_rect()
        p.fillRect(rect, QColor("white"))
        rng = self._range()
        if rng is None:
            p.setPen(QColor("#707070"))
            p.drawText(rect, Qt.AlignCenter, self._message)
            p.setPen(QColor("#a0a0a0"))
            p.drawRect(rect)
            return
        t = self._transform(rect)
        fm = p.fontMetrics()

        # Grid and tick labels
        xticks, xdec = nice_ticks(rng[0], rng[1], max(2, rect.width() // 90))
        yticks, ydec = nice_ticks(rng[2], rng[3], max(2, rect.height() // 50))
        grid = QPen(QColor("#e6e6e6"))
        for xv in xticks:
            px = t.map(QPointF(xv, 0)).x()
            p.setPen(grid)
            p.drawLine(QPointF(px, rect.top()), QPointF(px, rect.bottom()))
            p.setPen(QColor("#303030"))
            label = f"{xv:.{xdec}f}"
            w = fm.horizontalAdvance(label)
            p.drawText(QPointF(px - w / 2, rect.bottom() + fm.ascent() + 5), label)
        for yv in yticks:
            py = t.map(QPointF(0, yv)).y()
            p.setPen(grid)
            p.drawLine(QPointF(rect.left(), py), QPointF(rect.right(), py))
            p.setPen(QColor("#303030"))
            label = f"{yv:.{ydec}f}"
            w = fm.horizontalAdvance(label)
            p.drawText(QPointF(rect.left() - w - 6, py + fm.ascent() / 2 - 1), label)

        # Lines: polygons are in data coordinates; a cosmetic pen keeps them 1 px wide.
        p.save()
        p.setClipRect(rect)
        p.setRenderHint(QPainter.Antialiasing, len(self._lines) <= ANTIALIAS_MAX_LINES)
        p.setTransform(t)
        any_selected = bool(self._selected.any())
        # Unselected lines first (faded while a selection exists), the selected ones on top.
        for want in (False, True) if any_selected else (False,):
            for (poly, color), sel in zip(self._lines, self._selected):
                if sel != want:
                    continue
                if any_selected and not sel:
                    color = QColor(color)
                    color.setAlpha(70)
                pen = QPen(color, 2.6 if sel else 1.2)
                pen.setCosmetic(True)
                p.setPen(pen)
                p.drawPolyline(poly)
        p.restore()
        if self._overlay is not None:
            self._paint_overlay(p, rect, t)

        p.setPen(QColor("#a0a0a0"))
        p.drawRect(rect)
        self._paint_legend(p, rect)

    def _paint_overlay(self, p: QPainter, rect: QRect, t: QTransform) -> None:
        """Correlation line on its own scale: -1 at the bottom, +1 at the top, axis on the right."""
        poly, color = self._overlay
        sy = -rect.height() / 2.0
        t2 = QTransform(t.m11(), 0, 0, sy, t.dx(), rect.bottom() - (-1.0) * sy)
        fm = p.fontMetrics()
        for value in (-1.0, -0.5, 0.0, 0.5, 1.0):
            py = t2.map(QPointF(0, value)).y()
            p.setPen(QPen(color, 1))
            p.drawLine(QPointF(rect.right(), py), QPointF(rect.right() + 4, py))
            p.drawText(QPointF(rect.right() + 6, py + fm.ascent() / 2 - 1), f"{value:g}")
        p.save()
        p.setClipRect(rect)
        zero = QPen(color, 1, Qt.DashLine)
        zero.setCosmetic(True)
        p.setPen(zero)
        p.setOpacity(0.5)
        zy = t2.map(QPointF(0, 0)).y()
        p.drawLine(QPointF(rect.left(), zy), QPointF(rect.right(), zy))
        p.setOpacity(1.0)
        p.setRenderHint(QPainter.Antialiasing)
        p.setTransform(t2)
        pen = QPen(color, 2.2)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.drawPolyline(poly)
        p.restore()

    def _paint_legend(self, p: QPainter, rect: QRect) -> None:
        if not self._legend:
            return
        fm = p.fontMetrics()
        line_h = fm.height() + 2
        width = max(fm.horizontalAdvance(text) for text, _ in self._legend) + 34
        box = QRectF(rect.right() - width - 8, rect.top() + 8, width, line_h * len(self._legend) + 8)
        p.setPen(QColor("#c0c0c0"))
        p.setBrush(QColor(255, 255, 255, 225))
        p.drawRect(box)
        for i, (text, color) in enumerate(self._legend):
            y = box.top() + 4 + i * line_h + line_h / 2
            p.setPen(QPen(color, 2.5))
            p.drawLine(QPointF(box.left() + 6, y), QPointF(box.left() + 24, y))
            p.setPen(QColor("#202020"))
            p.drawText(QPointF(box.left() + 30, y + fm.ascent() / 2 - 2), text)

    # ------------------------------------------------------------ zoom / pan
    def zoom_at(self, center: QPointF | None, factor: float) -> None:
        """Zoom around a widget position (None = middle of the plot); factor < 1 zooms in."""
        rng = self._range()
        if rng is None:
            return
        rect = self._plot_rect()
        if center is None or not rect.contains(center.toPoint()):
            center = QPointF(rect.center())
        inv, ok = self._transform(rect).inverted()
        if not ok:
            return
        c = inv.map(center)
        x0, x1, y0, y1 = rng
        self._view = (c.x() - (c.x() - x0) * factor, c.x() + (x1 - c.x()) * factor,
                      c.y() - (c.y() - y0) * factor, c.y() + (y1 - c.y()) * factor)
        self.update()

    def zoom_in(self) -> None:
        self.zoom_at(None, 1 / ZOOM_STEP)

    def zoom_out(self) -> None:
        self.zoom_at(None, ZOOM_STEP)

    def set_pan_mode(self, on: bool) -> None:
        self.pan_mode = on
        if on:
            self.setCursor(Qt.OpenHandCursor)
        else:
            self.unsetCursor()

    def wheelEvent(self, event) -> None:
        if not event.modifiers() & Qt.ControlModifier or self._range() is None:
            event.ignore()
            return
        steps = event.angleDelta().y() / 120
        if steps:
            self.zoom_at(event.position(), ZOOM_STEP ** -steps)
        event.accept()

    def _start_pan(self, pos) -> None:
        self._pan = (pos, self._range())
        self.setCursor(Qt.ClosedHandCursor)

    def _move_pan(self, pos) -> None:
        start, (x0, x1, y0, y1) = self._pan
        t = self._transform(self._plot_rect())
        dx = (pos.x() - start.x()) / t.m11()
        dy = (pos.y() - start.y()) / t.m22()
        self._view = (x0 - dx, x1 - dx, y0 - dy, y1 - dy)
        self.update()

    # ------------------------------------------------------- mouse: zoom / select
    def mousePressEvent(self, event) -> None:
        if self._range() is None:
            return
        pos = event.position().toPoint()
        if event.button() == Qt.MiddleButton:
            self._start_pan(pos)
            return
        if event.button() == Qt.LeftButton:
            self._drag_start = pos
            self._dragging = False
            self._press_modifiers = event.modifiers()

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._pan is not None:
            self._move_pan(pos)
            return
        if self._drag_start is None:
            return
        if (self.pan_mode and not self._press_modifiers & Qt.ShiftModifier
                and (pos - self._drag_start).manhattanLength() >= DRAG_MIN):
            self._start_pan(self._drag_start)
            self._drag_start = None
            self._move_pan(pos)
            return
        if not self._dragging and (pos - self._drag_start).manhattanLength() >= DRAG_MIN:
            self._dragging = True
            self._rubber.show()
        if self._dragging:
            self._rubber.setGeometry(QRect(self._drag_start, pos).normalized())

    def mouseReleaseEvent(self, event) -> None:
        if self._pan is not None:
            self._pan = None
            self.set_pan_mode(self.pan_mode)  # back to the cursor of the mode
            return
        if self._drag_start is None or event.button() != Qt.LeftButton:
            return
        start, dragging = self._drag_start, self._dragging
        self._drag_start = None
        self._dragging = False
        self._rubber.hide()
        add = bool(self._press_modifiers & Qt.ControlModifier)
        if not dragging:
            self.line_clicked.emit(self.line_at(QPointF(start)), add)
            return
        area = QRect(start, event.position().toPoint()).normalized() & self._plot_rect()
        if area.width() < 2 or area.height() < 2:
            return
        inv, ok = self._transform(self._plot_rect()).inverted()
        if not ok:
            return
        a = inv.map(QPointF(area.topLeft()))
        b = inv.map(QPointF(area.bottomRight()))
        box = (min(a.x(), b.x()), max(a.x(), b.x()), min(a.y(), b.y()), max(a.y(), b.y()))
        if self._press_modifiers & Qt.ShiftModifier:
            self.lines_in_rect.emit(self.lines_in(*box), add)
            return
        self._view = box
        self.update()

    def line_at(self, pos: QPointF):
        """Tag of the line nearest to a widget position (within CLICK_TOLERANCE), else None."""
        rect = self._plot_rect()
        if self._range() is None or not rect.contains(pos.toPoint()):
            return None
        t = self._transform(rect)
        best, best_dist = None, float(CLICK_TOLERANCE)
        px, py = pos.x(), pos.y()
        for i, (xs, ys) in enumerate(self._arrays):
            sx = xs * t.m11() + t.dx()
            sy = ys * t.m22() + t.dy()
            if len(sx) == 1:
                d = math.hypot(sx[0] - px, sy[0] - py)
            else:
                ax, ay, bx, by = sx[:-1], sy[:-1], sx[1:], sy[1:]
                # Only the segments near the mouse in x.
                near = (np.minimum(ax, bx) <= px + best_dist) & (np.maximum(ax, bx) >= px - best_dist)
                if not near.any():
                    continue
                ax, ay, bx, by = ax[near], ay[near], bx[near], by[near]
                dx, dy = bx - ax, by - ay
                length2 = dx * dx + dy * dy
                with np.errstate(invalid="ignore", divide="ignore"):
                    u = np.where(length2 > 0, ((px - ax) * dx + (py - ay) * dy) / length2, 0.0)
                u = np.clip(u, 0.0, 1.0)
                d = float(np.min(np.hypot(ax + u * dx - px, ay + u * dy - py)))
            if d <= best_dist:
                best, best_dist = self._tags[i], d
        return best

    def lines_in(self, x0: float, x1: float, y0: float, y1: float) -> list:
        """Tags of the lines that run through the data rectangle x0..x1, y0..y1."""
        hits = []
        for (xs, ys), tag in zip(self._arrays, self._tags):
            order = np.argsort(xs, kind="stable")
            xs_o, ys_o = xs[order], ys[order]
            if xs_o[-1] < x0 or xs_o[0] > x1:
                continue
            # A polyline is continuous: inside x0..x1 it covers every y between the lowest
            # and the highest value there (data points plus the values at the borders).
            inner = ys_o[(xs_o >= x0) & (xs_o <= x1)]
            edges = np.interp([max(x0, xs_o[0]), min(x1, xs_o[-1])], xs_o, ys_o)
            values = np.concatenate([inner, edges])
            if values.min() <= y1 and values.max() >= y0:
                hits.append(tag)
        return hits

    def mouseDoubleClickEvent(self, _event) -> None:
        self.reset_zoom()

    def reset_zoom(self) -> None:
        self._view = None
        self.update()


class SpectraPlotWindow(QWidget):
    """MDI child: spectra of the chosen data sets; filtered by row, Sample ID or category."""

    settings_changed = Signal()  # data sets, mode, entries or data changed (for the settings dock)
    status_message = Signal(str)

    def __init__(self, datasets: list[DataWindow], treatments: list[Step] | None = None, parent=None) -> None:
        super().__init__(parent)
        self.datasets: list[DataWindow] = list(datasets)
        self.treatments: list[Step] = list(treatments or [])  # math treatments, applied in order
        self.mode = MODE_ROW
        self.selected: set[str] | None = None  # chosen entries; None = all
        self.show_ignored = False
        self.color_mode = COLOR_DATASET if len(self.datasets) > 1 else COLOR_CATEGORY
        self.reference: str | None = None  # reference column for COLOR_CORRELATION
        self.correlation_info = ""
        self.plot = SpectraPlot(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.plot)
        self.plot.line_clicked.connect(self._on_line_clicked)
        self.plot.lines_in_rect.connect(self._on_lines_in_rect)
        self.replot()

    # ------------------------------------------------------------- settings
    def set_datasets(self, datasets: list[DataWindow]) -> None:
        self.datasets = list(datasets)
        if self.mode not in dict(self.available_modes()):
            self.mode = MODE_ROW
            self.selected = None
        self.replot()

    def set_mode(self, mode: str) -> None:
        if mode != self.mode:
            self.mode = mode
            self.selected = None
            self.replot()

    def set_selected(self, keys: set[str] | None) -> None:
        self.selected = keys
        self.replot()

    def set_color_mode(self, mode: str) -> None:
        if mode != self.color_mode:
            self.color_mode = mode
            self.replot()

    def set_reference(self, name: str | None) -> None:
        if name != self.reference:
            self.reference = name
            self.replot()

    def available_references(self) -> list[str]:
        """Names of the reference value columns of the chosen data sets."""
        names: list[str] = []
        for win in self.datasets:
            for name, t in zip(win.df.columns, win.column_types):
                if t == ColumnType.REFERENCE and str(name) not in names:
                    names.append(str(name))
        return names

    def _reference_values(self, win: DataWindow) -> np.ndarray | None:
        col = next((i for i, (c, t) in enumerate(zip(win.df.columns, win.column_types))
                    if t == ColumnType.REFERENCE and str(c) == self.reference), None)
        if col is None:
            return None
        return pd.to_numeric(win.df.iloc[:, col], errors="coerce").to_numpy(dtype=float)

    def set_treatments(self, steps: list[Step]) -> None:
        self.treatments = [s for s in steps if s.enabled]
        self.replot()

    def set_show_ignored(self, on: bool) -> None:
        self.show_ignored = on
        self.replot()

    def drop_closed(self, alive: list[DataWindow]) -> None:
        """A data set was closed: forget it."""
        kept = [w for w in self.datasets if any(w is a for a in alive)]
        if len(kept) != len(self.datasets):
            self.set_datasets(kept)

    def data_changed(self, win: DataWindow) -> None:
        if any(win is w for w in self.datasets):
            if self.mode not in dict(self.available_modes()):
                self.mode = MODE_ROW
                self.selected = None
            self.replot()

    def available_modes(self) -> list[tuple[str, str]]:
        modes = [(MODE_ROW, "Row Index"), (MODE_SAMPLE_ID, "Sample ID / Sample Number")]
        for prefix, column_type, suffix in COLUMN_MODES:
            seen: list[str] = []
            for win in self.datasets:
                for name, t in zip(win.df.columns, win.column_types):
                    if t == column_type and str(name) not in seen:
                        seen.append(str(name))
            modes += [(prefix + name, name + suffix) for name in seen]
        return modes

    # --------------------------------------------------------------- entries
    def _mode_column(self, win: DataWindow) -> int | None:
        """Column of the chosen mode in a data set (None for the row index or if missing)."""
        if self.mode == MODE_SAMPLE_ID:
            return column_of_type(win, ColumnType.SAMPLE_ID)
        for prefix, column_type, _ in COLUMN_MODES:
            if self.mode.startswith(prefix):
                name = self.mode[len(prefix):]
                return next((i for i, (c, t) in enumerate(zip(win.df.columns, win.column_types))
                             if t == column_type and str(c) == name), None)
        return None

    def _mode_name(self) -> str | None:
        """Name of the chosen column (None for row index and Sample ID)."""
        for prefix, _, _ in COLUMN_MODES:
            if self.mode.startswith(prefix):
                return self.mode[len(prefix):]
        return None

    def is_value_mode(self) -> bool:
        """Date or reference value chosen: colors follow a gradient of the values."""
        return self.mode.startswith((MODE_DATE, MODE_REFERENCE))

    def _row_keys(self, win: DataWindow) -> list[str] | None:
        """Entry key of every row of a data set; None if the column is missing."""
        n = win.model.rowCount()
        if self.mode == MODE_ROW:
            return [str(r + 1) for r in range(n)]
        col = self._mode_column(win)
        if col is None:
            return None
        return [entry_key(v) for v in win.df.iloc[:, col].tolist()]

    def _row_values(self, win: DataWindow) -> np.ndarray | None:
        """Numbers of the chosen date (seconds) or reference column, NaN if empty."""
        col = self._mode_column(win)
        if col is None:
            return None
        series = win.df.iloc[:, col]
        if self.mode.startswith(MODE_DATE):
            return date_seconds(series)
        return pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)

    def _used_rows(self, win: DataWindow) -> list[int]:
        n = win.model.rowCount()
        if self.show_ignored:
            return list(range(n))
        ignored = set(win.ignored_rows())
        return [r for r in range(n) if r not in ignored]

    def entries(self) -> list[tuple[str, int]]:
        """Entries of the chosen column (or row numbers) with their number of spectra."""
        counts: dict[str, int] = {}
        order: dict[str, float] = {}
        value_mode = self.is_value_mode()
        for win in self.datasets:
            keys = self._row_keys(win)
            if keys is None:
                continue
            values = self._row_values(win) if value_mode else None
            for r in self._used_rows(win):
                counts[keys[r]] = counts.get(keys[r], 0) + 1
                if values is not None:
                    order[keys[r]] = values[r]
        items = list(counts.items())
        if self.mode == MODE_ROW:
            items.sort(key=lambda kv: int(kv[0]))
        elif value_mode:  # by value, empty entries last
            items.sort(key=lambda kv: (not np.isfinite(order.get(kv[0], np.nan)), order.get(kv[0], 0)))
        return items

    # ------------------------------------------------------------------ plot
    def _shown_rows(self, win: DataWindow, keys: list[str]) -> list[int]:
        return [r for r in self._used_rows(win) if self.selected is None or keys[r] in self.selected]

    def _line_label(self, win: DataWindow, row: int, key: str) -> str:
        """Legend text of a single spectrum."""
        if self.mode == MODE_ROW:
            text = f"Row {row + 1}"
        elif self.mode.startswith(MODE_DATE):
            seconds = self._values_cache.get(id(win), [np.nan] * (row + 1))[row]
            when = (pd.Timestamp(seconds, unit="s").strftime("%d.%m.%Y %H:%M") if np.isfinite(seconds)
                    else EMPTY_KEY)
            text = f"{when}  (row {row + 1})"
        elif self.is_value_mode():
            text = f"{key}  (row {row + 1})"
        else:
            text = key
        if len(self.datasets) > 1:
            text += f" - {win.windowTitle()}"
        return text

    def _entry_colors(self, shown: list[tuple[DataWindow, int, str]]):
        """Colors of the shown spectra for COLOR_CATEGORY: (list of QColor, legend)."""
        n = len(shown)
        if self.is_value_mode():
            values = np.array([v for v in (self._values_cache[id(w)][r] for w, r, _ in shown)], dtype=float)
            if n <= LEGEND_SPECTRA_MAX:
                # Few spectra: each its own color along the gradient, sorted by value in the legend.
                finite = values[np.isfinite(values)]
                lo, hi = (finite.min(), finite.max()) if finite.size else (0.0, 0.0)
                colors = [gradient_color((v - lo) / (hi - lo) if hi > lo else 0.5) if np.isfinite(v)
                          else QColor(GRAY) for v in values]
                order = sorted(range(n), key=lambda i: (not np.isfinite(values[i]), values[i]))
                legend = [(self._line_label(*shown[i]), colors[i]) for i in order]
                return colors, legend
            groups = value_groups(values, self.mode.startswith(MODE_DATE))
            colors = [groups.color_of(v) for v in values]
            return colors, groups.legend(values)
        if self.mode.startswith(MODE_CATEGORY):
            entry_colors = {k: QColor(PALETTE[i % len(PALETTE)]) for i, (k, _) in enumerate(self.entries())}
            colors = [entry_colors.get(k, QColor("black")) for _, _, k in shown]
            shown_keys = {k for _, _, k in shown}
            legend = [(k, c) for k, c in entry_colors.items() if k in shown_keys]
            return colors, legend
        # Row index / Sample ID: one color per spectrum; a legend while they are few.
        if n <= LEGEND_SPECTRA_MAX:
            colors = [QColor(PALETTE[i]) for i in range(n)]
            return colors, [(self._line_label(*s), c) for s, c in zip(shown, colors)]
        return [QColor(PALETTE[r % len(PALETTE)]) for _, r, _ in shown], []

    def replot(self) -> None:
        names = ", ".join(w.windowTitle() for w in self.datasets)
        title = f"Spectra - {names}" if names else "Spectra"
        if self.treatments:
            title += f"  [{describe(self.treatments)}]"
        self.setWindowTitle(title)
        by_entry = self.color_mode == COLOR_CATEGORY
        correlation = self.color_mode == COLOR_CORRELATION
        if correlation:
            refs = self.available_references()
            if self.reference not in refs:
                self.reference = refs[0] if refs else None
        lines, legend = [], []
        shown_all: list[tuple[DataWindow, int, str]] = []  # (data set, row, key) of every line
        self._values_cache = {}
        reversed_x = None
        corr_x = None                  # x axis the correlation is computed on (first data set)
        corr_y: list[np.ndarray] = []  # spectra with a reference value
        corr_ref: list[float] = []
        skipped_axis = False
        too_short = False
        for d, win in enumerate(self.datasets):
            data = spectra_of(win)
            keys = self._row_keys(win)
            if data is None or keys is None:
                continue
            x, y = data
            if self.treatments:
                x, y = apply_treatments(x, y, self.treatments)
                if len(x) < 2:
                    too_short = True
                    continue
            if reversed_x is None and len(x) > 1:
                reversed_x = bool(x[0] > x[-1])  # e.g. wavenumbers: keep the order of the file
            if by_entry and self.is_value_mode():
                self._values_cache[id(win)] = self._row_values(win)
            ds_color = QColor(PALETTE[d % len(PALETTE)])
            ref = self._reference_values(win) if correlation and self.reference else None
            same_axis = corr_x is None or (len(x) == len(corr_x) and np.allclose(x, corr_x))
            if ref is not None and corr_x is None:
                corr_x = x
            rows = self._shown_rows(win, keys)
            for r in rows:
                if correlation:
                    color = QColor(GRAY)
                    if ref is not None and np.isfinite(ref[r]) and np.isfinite(y[r]).all():
                        if same_axis:
                            corr_y.append(y[r])
                            corr_ref.append(ref[r])
                        else:
                            skipped_axis = True
                else:
                    color = ds_color  # replaced below for COLOR_CATEGORY
                lines.append((x, y[r], color, (win, r)))
                shown_all.append((win, r, keys[r]))
            if self.color_mode == COLOR_DATASET and rows:
                legend.append((win.windowTitle(), ds_color))

        overlay = None
        self.correlation_info = ""
        if by_entry:
            colors, legend = self._entry_colors(shown_all)
            lines = [(x, yy, c, tag) for (x, yy, _, tag), c in zip(lines, colors)]
        elif correlation:
            if self.reference is None:
                self.correlation_info = "The data sets have no reference value columns."
            elif len(corr_ref) < MIN_CORRELATION_SAMPLES:
                self.correlation_info = (f"Correlation needs at least {MIN_CORRELATION_SAMPLES} shown spectra "
                                         f"with a value of '{self.reference}' ({len(corr_ref)} found).")
            else:
                r_values = correlation_spectrum(np.vstack(corr_y), np.array(corr_ref))
                overlay = (corr_x, r_values, QColor(CORRELATION_COLOR))
                self.correlation_info = f"Correlation with '{self.reference}' from {len(corr_ref)} samples"
                if skipped_axis:
                    self.correlation_info += " (data sets with another spectral axis not used)"
                legend = [(f"r with {self.reference} (n = {len(corr_ref)})", QColor(CORRELATION_COLOR))]
        message = "No data set chosen" if not self.datasets else "No spectra chosen"
        if too_short and not lines:
            message = "The spectra are too short for the math treatment"
        self.plot.set_lines(lines, legend, bool(reversed_x), message, overlay)
        self._line_count = len(lines)
        self.update_selection()
        self.settings_changed.emit()

    # ------------------------------------------------------------ selection
    def update_selection(self) -> None:
        """Show the samples selected in the data sets as highlighted lines."""
        selected = {id(w): set(w.selected_rows()) for w in self.datasets}
        self.plot.set_selected(lambda tag: tag[1] in selected.get(id(tag[0]), ()))

    def _select(self, tags: list, add: bool) -> None:
        """Select the samples of the lines in their data sets (replaces the selection unless add)."""
        rows: dict[int, list[int]] = {id(w): [] for w in self.datasets}
        for win, row in tags:
            rows[id(win)].append(row)
        total = 0
        for win in self.datasets:
            chosen = rows[id(win)]
            if chosen or not add:
                win.select_rows(chosen, add=add)
            total += len(chosen)
        self.update_selection()
        names = ", ".join(w.windowTitle() for w in self.datasets if rows[id(w)])
        self.status_message.emit(f"{total} sample(s) selected in {names}" if total
                                 else "No spectrum selected")

    def _on_line_clicked(self, tag, add: bool) -> None:
        if tag is None:
            if not add:
                self._select([], False)  # click into empty space: clear the selection
            return
        win, row = tag
        self._select([tag], add)
        label = f"row {row + 1}"
        sample_id = column_of_type(win, ColumnType.SAMPLE_ID)
        if sample_id is not None:
            label += f", Sample ID {entry_key(win.df.iat[row, sample_id])}"
        keys = self._row_keys(win)
        name = self._mode_name()
        if keys is not None and name is not None:
            label += f", {name} = {keys[row]}"
        self.status_message.emit(f"Selected in {win.windowTitle()}: {label}")

    def _on_lines_in_rect(self, tags: list, add: bool) -> None:
        self._select(tags, add)

    # --------------------------------------------------------------- export
    def copy_image(self) -> None:
        QApplication.clipboard().setPixmap(self.plot.grab())
        self.status_message.emit("Spectra plot copied to the clipboard")

    def save_image(self) -> None:
        settings = QSettings()
        start_dir = Path(settings.value("paths/last_image_dir", str(Path.home())))
        stem = re.sub(r'[\\/:*?"<>|]+', "_", self.windowTitle()).strip() or "Spectra"
        file_name, chosen = QFileDialog.getSaveFileName(
            self, "Save Spectra Plot", str(start_dir / f"{stem}.png"), ";;".join(IMAGE_FILTERS.values()))
        if not file_name:
            return
        path = Path(file_name)
        suffix = ".jpg" if path.suffix.lower() == ".jpeg" else path.suffix.lower()
        if suffix not in IMAGE_FILTERS:
            wanted = next((e for e, f in IMAGE_FILTERS.items() if f == chosen), ".png")
            path = path.with_name(path.name + wanted)
        settings.setValue("paths/last_image_dir", str(path.parent))
        quality = 95 if path.suffix.lower() in (".jpg", ".jpeg") else -1
        if self.plot.grab().save(str(path), None, quality):
            self.status_message.emit(f"Spectra plot saved as {path.name}")
        else:
            QMessageBox.critical(self, "Save Spectra Plot", f"Could not write the file:\n{path}")

    @property
    def line_count(self) -> int:
        return self._line_count
