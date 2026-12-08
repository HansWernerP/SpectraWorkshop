"""Analysis > Validation: scatter plot of predicted against reference values with the statistics
of WinISI MONITOR, plus the settings panel shown in a dock on the right."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontDatabase, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QRadioButton,
    QSplitter,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from spectra_workshop.core.column_types import ColumnType
from spectra_workshop.ui.data_window import DataWindow
from spectra_workshop.ui.dialogs.prediction_dialog import prediction_columns
from spectra_workshop.ui.spectra_plot import nice_ticks
from spectra_workshop.core.validation import GH_LIMIT, NH_LIMIT, T_LIMIT, report, used_mask, validation_stats

SHOW_NIR = "nir"
SHOW_GH = "gh"
SHOW_NH = "nh"
SHOW_DIFF = "diff"
SHOW_TEXTS = {SHOW_NIR: "Predicted (NIR)", SHOW_GH: "Global H (GH)", SHOW_NH: "Neighbourhood H (NH)",
              SHOW_DIFF: "Difference (Predicted - Reference)"}

POINT_COLOR = QColor("#1f77b4")
SELECTED_COLOR = QColor("#d62728")
LINE_COLOR = QColor("#7f7f7f")
FIT_COLOR = QColor("#2ca02c")
LIMIT_COLOR = QColor("#ff7f0e")
POINT_RADIUS = 3.5
CLICK_TOLERANCE = 6


@dataclass
class EquationInfo:
    name: str
    sec: float


# ============================================================================ plot
def _clip(segment, rng):
    """Liang-Barsky: part of the line segment (x0, y0, x1, y1) inside the range, or None."""
    x0, y0, x1, y1 = segment
    xmin, xmax, ymin, ymax = rng
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - xmin), (dx, xmax - x0), (-dy, y0 - ymin), (dy, ymax - y0)):
        if p == 0:
            if q < 0:
                return None
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return None
    return x0 + t0 * dx, y0 + t0 * dy, x0 + t1 * dx, y0 + t1 * dy


class ScatterPlot(QWidget):
    """Points drawn with QPainter; click a point to select its sample (Ctrl adds)."""

    point_clicked = Signal(object, bool)  # row of the point (None = empty space), add to selection

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(300, 220)
        self.setMouseTracking(True)
        self._x = np.zeros(0)
        self._y = np.zeros(0)
        self._rows: list[int] = []
        self._labels: list[str] = []
        self._selected: set[int] = set()
        self._x_title = self._y_title = ""
        self._lines: list[tuple[tuple[float, float, float, float], QColor, Qt.PenStyle]] = []
        self._range = None
        self._message = "No values to show"

    def sizeHint(self) -> QSize:
        return QSize(520, 440)

    def set_points(self, x, y, rows, labels, x_title, y_title, lines, message="No values to show",
                   square=False) -> None:
        """lines: list of (x0, y0, x1, y1, color, style) in data coordinates (clipped to the plot)."""
        self._x, self._y = np.asarray(x, float), np.asarray(y, float)
        self._rows, self._labels = list(rows), list(labels)
        self._x_title, self._y_title = x_title, y_title
        self._message = message
        self._range = None
        if len(self._x):
            x0, x1 = float(self._x.min()), float(self._x.max())
            y0, y1 = float(self._y.min()), float(self._y.max())
            if square:  # same range on both axes (predicted against reference)
                x0 = y0 = min(x0, y0)
                x1 = y1 = max(x1, y1)
            px = (x1 - x0) * 0.05 or abs(x1) * 0.05 or 1.0
            py = (y1 - y0) * 0.05 or abs(y1) * 0.05 or 1.0
            self._range = (x0 - px, x1 + px, y0 - py, y1 + py)
        self._lines = [((a, b, c, d), color, style) for a, b, c, d, color, style in lines]
        self.update()

    def set_selected(self, rows: set[int]) -> None:
        self._selected = set(rows)
        self.update()

    # ---------------------------------------------------------------- geometry
    def _plot_rect(self) -> QRectF:
        fm = QFontMetrics(self.font())
        left = 60
        if self._range is not None:
            ticks, dec = nice_ticks(self._range[2], self._range[3])
            left = max(fm.horizontalAdvance(f"{t:.{dec}f}") for t in ticks) + 14 + fm.height()
        bottom = 2 * fm.height() + 16
        return QRectF(left, 12, max(self.width() - left - 16, 10), max(self.height() - bottom - 12, 10))

    def _to_screen(self, rect: QRectF, x, y):
        x0, x1, y0, y1 = self._range
        sx = rect.left() + (np.asarray(x) - x0) / (x1 - x0) * rect.width()
        sy = rect.bottom() - (np.asarray(y) - y0) / (y1 - y0) * rect.height()
        return sx, sy

    # ------------------------------------------------------------------ paint
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.white)
        rect = self._plot_rect()
        fm = QFontMetrics(self.font())
        if self._range is None:
            p.setPen(Qt.gray)
            p.drawText(self.rect(), Qt.AlignCenter, self._message)
            return
        x0, x1, y0, y1 = self._range
        # grid and ticks
        grid = QPen(QColor("#e6e6e6"))
        xt, xd = nice_ticks(x0, x1)
        yt, yd = nice_ticks(y0, y1)
        for t in xt:
            sx, _ = self._to_screen(rect, t, y0)
            p.setPen(grid)
            p.drawLine(QPointF(sx, rect.top()), QPointF(sx, rect.bottom()))
            p.setPen(Qt.black)
            text = f"{t:.{xd}f}"
            p.drawText(QPointF(sx - fm.horizontalAdvance(text) / 2, rect.bottom() + fm.ascent() + 4), text)
        for t in yt:
            _, sy = self._to_screen(rect, x0, t)
            p.setPen(grid)
            p.drawLine(QPointF(rect.left(), sy), QPointF(rect.right(), sy))
            p.setPen(Qt.black)
            text = f"{t:.{yd}f}"
            p.drawText(QPointF(rect.left() - fm.horizontalAdvance(text) - 5, sy + fm.ascent() / 2 - 1), text)
        p.setPen(Qt.black)
        p.drawRect(rect)
        # axis titles
        p.drawText(QRectF(rect.left(), rect.bottom() + fm.height() + 6, rect.width(), fm.height() + 4),
                   Qt.AlignCenter, self._x_title)
        p.save()
        p.translate(4 + fm.ascent(), rect.center().y())
        p.rotate(-90)
        p.drawText(QRectF(-rect.height() / 2, -fm.ascent(), rect.height(), fm.height() + 2),
                   Qt.AlignCenter, self._y_title)
        p.restore()

        p.setClipRect(rect)
        p.setRenderHint(QPainter.Antialiasing)
        for segment, color, style in self._lines:
            clipped = _clip(segment, self._range)
            if clipped is None:
                continue
            a, b, c, d = clipped
            p.setPen(QPen(color, 1.5, style))
            sa, sb = self._to_screen(rect, [a, c], [b, d])
            p.drawLine(QPointF(sa[0], sb[0]), QPointF(sa[1], sb[1]))
        sx, sy = self._to_screen(rect, self._x, self._y)
        p.setPen(QPen(POINT_COLOR.darker(130), 1))
        p.setBrush(POINT_COLOR)
        selected = []
        for i, (a, b) in enumerate(zip(sx.tolist(), sy.tolist())):
            if self._rows[i] in self._selected:
                selected.append((a, b))
                continue
            p.drawEllipse(QPointF(a, b), POINT_RADIUS, POINT_RADIUS)
        p.setPen(QPen(SELECTED_COLOR.darker(130), 1))
        p.setBrush(SELECTED_COLOR)
        for a, b in selected:  # on top
            p.drawEllipse(QPointF(a, b), POINT_RADIUS + 1.5, POINT_RADIUS + 1.5)

    # ------------------------------------------------------------------ mouse
    def point_at(self, pos) -> int | None:
        if self._range is None or not len(self._x):
            return None
        sx, sy = self._to_screen(self._plot_rect(), self._x, self._y)
        d = (sx - pos.x()) ** 2 + (sy - pos.y()) ** 2
        i = int(d.argmin())
        return i if d[i] <= CLICK_TOLERANCE ** 2 else None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            i = self.point_at(event.position())
            self.point_clicked.emit(None if i is None else self._rows[i],
                                    bool(event.modifiers() & Qt.ControlModifier))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        i = self.point_at(event.position())
        if i is None:
            QToolTip.hideText()
        else:
            QToolTip.showText(event.globalPosition().toPoint(),
                              f"{self._labels[i]}\n{self._x_title}: {self._x[i]:.4g}\n"
                              f"{self._y_title}: {self._y[i]:.4g}", self)
        super().mouseMoveEvent(event)


# ========================================================================== window
class ValidationWindow(QWidget):
    """MDI child: scatter plot (left) and statistics (right) of one data set."""

    settings_changed = Signal()
    status_message = Signal(str)

    def __init__(self, window: DataWindow, equations: list[EquationInfo], eqa_name: str, parent=None) -> None:
        super().__init__(parent)
        self.data = window
        self.equations = list(equations)
        self.eqa_name = eqa_name
        self.reference: str | None = None
        self.equation: str | None = self.equations[0].name if self.equations else None
        self.show_value = SHOW_NIR
        self.reference_on_y = True
        self.zero_is_missing = True
        self.use_ignored = False
        self._rows: list[int] = []

        self.plot = ScatterPlot()
        self.plot.point_clicked.connect(self._on_point_clicked)
        self.plot.setContextMenuPolicy(Qt.CustomContextMenu)
        self.plot.customContextMenuRequested.connect(self._plot_menu)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPointSize(max(8, font.pointSize() - 1))
        self.text.setFont(font)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self.plot)
        splitter.addWidget(self.text)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

        refs = self.available_references()
        if refs:
            self.set_reference(self._default_reference(refs), notify=False)
        self.setWindowTitle(f"Validation - {window.windowTitle()} ({eqa_name})")
        self.replot()

    # ---------------------------------------------------------------- choices
    def available_references(self) -> list[str]:
        """Reference value columns of the data set with numbers."""
        out = []
        for i, t in enumerate(self.data.column_types):
            if t == ColumnType.REFERENCE:
                values = self.data.df.iloc[:, i]
                if np.issubdtype(values.dtype, np.number) and not np.issubdtype(values.dtype, np.bool_):
                    out.append(str(self.data.df.columns[i]))
        return out

    def _default_reference(self, refs: list[str]) -> str:
        names = {e.name.strip().upper() for e in self.equations}
        return next((r for r in refs if r.strip().upper() in names), refs[0])

    def set_reference(self, name: str | None, notify: bool = True) -> None:
        self.reference = name
        if name is not None:  # equation with the same name as the reference value
            match = next((e.name for e in self.equations if e.name.strip().upper() == name.strip().upper()), None)
            if match is not None:
                self.equation = match
        if notify:
            self.replot()

    def set_equation(self, name: str) -> None:
        self.equation = name
        self.replot()

    def set_show(self, value: str) -> None:
        self.show_value = value
        self.replot()

    def set_reference_on_y(self, on: bool) -> None:
        self.reference_on_y = on
        self.replot()

    def set_zero_is_missing(self, on: bool) -> None:
        self.zero_is_missing = on
        self.replot()

    def set_use_ignored(self, on: bool) -> None:
        self.use_ignored = on
        self.replot()

    def data_changed(self) -> None:
        refs = self.available_references()
        if self.reference not in refs:
            self.reference = self._default_reference(refs) if refs else None
        self.replot()

    def _sec(self) -> float:
        return next((e.sec for e in self.equations if e.name == self.equation), math.nan)

    def _column(self, name: str) -> np.ndarray | None:
        df = self.data.df
        if name not in df.columns:
            return None
        return df[name].to_numpy(dtype=float)

    # ----------------------------------------------------------------- plotting
    def replot(self) -> None:
        self._rows = []
        if self.reference is None or self.equation is None:
            self.plot.set_points([], [], [], [], "", "", [], "The data set has no reference values.")
            self.text.setPlainText("The data set has no reference value columns.")
            self.settings_changed.emit()
            return
        pred_name, gh_name, nh_name = prediction_columns(self.equation)
        ref = self._column(self.reference)
        pred = self._column(pred_name)
        if pred is None:
            msg = f"Column '{pred_name}' is missing (deleted?). Run the validation again."
            self.plot.set_points([], [], [], [], "", "", [], msg)
            self.text.setPlainText(msg)
            self.settings_changed.emit()
            return
        nan = np.full(len(pred), np.nan)
        gh = self._column(gh_name)
        nh = self._column(nh_name)
        gh = nan if gh is None else gh
        nh = nan if nh is None else nh

        mask = used_mask(ref, pred, self.zero_is_missing)
        if not self.use_ignored:
            ignored = self.data.ignored_rows()
            if ignored:
                mask[ignored] = False
        rows = np.nonzero(mask)[0].tolist()
        self._rows = rows
        ids = self.data.df.iloc[:, 0]
        labels = [str(ids.iat[r]) for r in rows]
        r, p, g, n = ref[mask], pred[mask], gh[mask], nh[mask]
        sec = self._sec()
        st = validation_stats(r, p, g, n)
        title = f"Validation: {self.data.windowTitle()} with {self.eqa_name}"
        self.text.setPlainText(report(title, self.reference, self.equation, sec, st,
                                      list(zip(labels, r.tolist(), p.tolist(), g.tolist(), n.tolist()))))

        value = {SHOW_NIR: p, SHOW_GH: g, SHOW_NH: n, SHOW_DIFF: p - r}[self.show_value]
        value_title = {SHOW_NIR: f"{self.equation} predicted (NIR)", SHOW_GH: f"{self.equation} GH",
                       SHOW_NH: f"{self.equation} NH",
                       SHOW_DIFF: f"{self.equation} predicted - {self.reference}"}[self.show_value]
        ref_title = f"{self.reference} (reference)"
        ok = np.isfinite(value)
        lines = self._lines(r[ok], value[ok], st, sec)
        if self.reference_on_y:
            x, y, xt, yt = value[ok], r[ok], value_title, ref_title
        else:
            x, y, xt, yt = r[ok], value[ok], ref_title, value_title
            lines = [(b, a, d, c, color, style) for a, b, c, d, color, style in lines]
        message = "No samples with reference and predicted values."
        if self.show_value in (SHOW_GH, SHOW_NH) and mask.any() and not ok.any():
            message = f"No {SHOW_TEXTS[self.show_value]} values (no PCA / score file)."
        self.plot.set_points(x, y, [rows[i] for i in np.nonzero(ok)[0]],
                             [labels[i] for i in np.nonzero(ok)[0]], xt, yt, lines, message,
                             square=self.show_value == SHOW_NIR)
        self.update_selection()
        self.settings_changed.emit()

    def _lines(self, ref, value, st, sec):
        """Guide lines as (value0, ref0, value1, ref1, color, style), i.e. value on x, reference on y."""
        if not len(ref):
            return []
        big = 1e6 * (abs(ref).max() + abs(value).max() + 1)
        lines = []
        vmin, vmax = -big, big
        if self.show_value == SHOW_NIR:
            lines.append((vmin, vmin, vmax, vmax, LINE_COLOR, Qt.DashLine))  # 1:1
            if math.isfinite(st.slope):
                lines.append((vmin, st.intercept + st.slope * vmin, vmax, st.intercept + st.slope * vmax,
                              FIT_COLOR, Qt.SolidLine))
        elif self.show_value == SHOW_DIFF:
            lines.append((0, -big, 0, big, LINE_COLOR, Qt.DashLine))
            if math.isfinite(sec) and sec > 0:
                for lim in (T_LIMIT * sec, -T_LIMIT * sec):
                    lines.append((lim, -big, lim, big, LIMIT_COLOR, Qt.DotLine))
        else:
            lim = GH_LIMIT if self.show_value == SHOW_GH else NH_LIMIT
            lines.append((lim, -big, lim, big, LIMIT_COLOR, Qt.DotLine))
        return lines

    # ---------------------------------------------------------------- selection
    def update_selection(self) -> None:
        self.plot.set_selected(set(self.data.selected_rows()))

    def _on_point_clicked(self, row, add: bool) -> None:
        if row is None:
            if not add:
                self.data.clear_row_selection()
            return
        self.data.select_rows([row], add=add)
        self.status_message.emit(f"Sample {self.data.df.iloc[row, 0]} (row {row + 1}) selected")

    def _plot_menu(self, pos) -> None:
        menu = QMenu(self)
        copy_plot = menu.addAction("Copy Plot")
        copy_text = menu.addAction("Copy Statistics")
        chosen = menu.exec(self.plot.mapToGlobal(pos))
        if chosen is copy_plot:
            QApplication.clipboard().setPixmap(self.plot.grab())
            self.status_message.emit("Plot copied to the clipboard")
        elif chosen is copy_text:
            QApplication.clipboard().setText(self.text.toPlainText())
            self.status_message.emit("Statistics copied to the clipboard")


# =========================================================================== panel
class ValidationSettingsPanel(QWidget):
    """Dock content: settings of the active validation window. Every change is applied at once."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._window: ValidationWindow | None = None
        self._updating = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        layout.addWidget(self._title("Reference Value"))
        self.ref_combo = QComboBox()
        self.ref_combo.currentTextChanged.connect(self._on_reference)
        layout.addWidget(self.ref_combo)

        layout.addWidget(self._title("Equation"))
        self.eq_combo = QComboBox()
        self.eq_combo.currentTextChanged.connect(self._on_equation)
        layout.addWidget(self.eq_combo)

        layout.addWidget(self._title("Show"))
        self.show_group = QButtonGroup(self)
        for key, text in SHOW_TEXTS.items():
            button = QRadioButton(text)
            button.setProperty("key", key)
            self.show_group.addButton(button)
            layout.addWidget(button)
        self.show_group.buttonClicked.connect(self._on_show)

        layout.addWidget(self._title("Reference Values On"))
        self.axis_group = QButtonGroup(self)
        self.on_y = QRadioButton("Y axis")
        self.on_x = QRadioButton("X axis")
        for b in (self.on_y, self.on_x):
            self.axis_group.addButton(b)
            layout.addWidget(b)
        self.axis_group.buttonClicked.connect(self._on_axis)

        layout.addWidget(self._title("Samples"))
        self.zero_check = QCheckBox("Reference or prediction 0 = missing")
        self.zero_check.setToolTip("WinISI stores missing reference values as 0")
        self.zero_check.toggled.connect(self._on_zero)
        layout.addWidget(self.zero_check)
        self.ignored_check = QCheckBox("Include ignored samples")
        self.ignored_check.toggled.connect(self._on_ignored)
        layout.addWidget(self.ignored_check)
        layout.addStretch(1)
        self.set_window(None)

    @staticmethod
    def _title(text: str) -> QLabel:
        label = QLabel(text)
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        return label

    def set_window(self, window: ValidationWindow | None) -> None:
        if self._window is not None:
            try:
                self._window.settings_changed.disconnect(self.refresh)
            except (RuntimeError, TypeError):
                pass
        self._window = window
        if window is not None:
            window.settings_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        w = self._window
        self.setEnabled(w is not None)
        self._updating = True
        try:
            self.ref_combo.clear()
            self.eq_combo.clear()
            if w is None:
                return
            self.ref_combo.addItems(w.available_references())
            self.ref_combo.setCurrentText(w.reference or "")
            self.eq_combo.addItems([e.name for e in w.equations])
            self.eq_combo.setCurrentText(w.equation or "")
            for b in self.show_group.buttons():
                b.setChecked(b.property("key") == w.show_value)
            (self.on_y if w.reference_on_y else self.on_x).setChecked(True)
            self.zero_check.setChecked(w.zero_is_missing)
            self.ignored_check.setChecked(w.use_ignored)
        finally:
            self._updating = False

    def _apply(self, action) -> None:
        if self._window is not None and not self._updating:
            action(self._window)

    def _on_reference(self, text: str) -> None:
        if text:
            self._apply(lambda w: w.set_reference(text))

    def _on_equation(self, text: str) -> None:
        if text:
            self._apply(lambda w: w.set_equation(text))

    def _on_show(self, button) -> None:
        self._apply(lambda w: w.set_show(button.property("key")))

    def _on_axis(self, _button) -> None:
        self._apply(lambda w: w.set_reference_on_y(self.on_y.isChecked()))

    def _on_zero(self, on: bool) -> None:
        self._apply(lambda w: w.set_zero_is_missing(on))

    def _on_ignored(self, on: bool) -> None:
        self._apply(lambda w: w.set_use_ignored(on))
