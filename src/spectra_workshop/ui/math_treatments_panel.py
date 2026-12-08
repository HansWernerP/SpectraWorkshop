"""Dock content 'Math Treatments': checkable, reorderable pretreatments with their parameters."""

from __future__ import annotations

import json

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from spectra_workshop.core.math_treatments import (
    DEFAULT_PARAMS,
    DERIVATIVE,
    DERIVATIVE_LABELS,
    DERIVATIVE_RANGES,
    DESCRIPTIONS,
    DETREND,
    DETREND_RANGE,
    KINDS,
    NAMES,
    Step,
    default_steps,
)

SETTINGS_KEY = "math/treatments"
STEP_ROLE = Qt.UserRole


class MathTreatmentsPanel(QWidget):
    """The checked methods are applied from top to bottom to the spectra of all spectra windows."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._updating = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        hint = QLabel("Checked methods are applied from top to bottom. Drag to change the order.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setDefaultDropAction(Qt.MoveAction)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.itemChanged.connect(self._on_item_changed)
        self.list.currentItemChanged.connect(lambda *_: self._show_parameters())
        self.list.model().rowsMoved.connect(lambda *_: self._on_order_changed())
        layout.addWidget(self.list, 1)

        buttons = QHBoxLayout()
        self.btn_up = QPushButton(self.style().standardIcon(QStyle.SP_ArrowUp), "")
        self.btn_up.setToolTip("Move the selected method up")
        self.btn_up.clicked.connect(lambda: self.move_current(-1))
        self.btn_down = QPushButton(self.style().standardIcon(QStyle.SP_ArrowDown), "")
        self.btn_down.setToolTip("Move the selected method down")
        self.btn_down.clicked.connect(lambda: self.move_current(1))
        self.btn_none = QPushButton("None")
        self.btn_none.setToolTip("Uncheck all methods: show the raw spectra")
        self.btn_none.clicked.connect(self.uncheck_all)
        self.btn_reset = QPushButton("Reset")
        self.btn_reset.setToolTip("Default order and parameters, nothing checked")
        self.btn_reset.clicked.connect(lambda: self.set_steps(default_steps()))
        for b in (self.btn_up, self.btn_down):
            buttons.addWidget(b)
        buttons.addStretch(1)
        buttons.addWidget(self.btn_none)
        buttons.addWidget(self.btn_reset)
        layout.addLayout(buttons)

        self.param_box = QGroupBox("Parameters")
        box_layout = QVBoxLayout(self.param_box)
        self.param_form = QFormLayout()
        self.detrend_order = QSpinBox()
        self.detrend_order.setRange(*DETREND_RANGE)
        self.detrend_order.setToolTip("Order of the polynomial: 0 = mean, 1 = line, 2 = quadratic ...")
        self.detrend_order.valueChanged.connect(self._on_param_changed)
        self.deriv_spins: list[QSpinBox] = []
        for label, (lo, hi) in zip(DERIVATIVE_LABELS, DERIVATIVE_RANGES):
            spin = QSpinBox()
            spin.setRange(lo, hi)
            spin.valueChanged.connect(self._on_param_changed)
            self.deriv_spins.append(spin)
        self.deriv_spins[0].setToolTip("Order of the derivative (0 = smoothing only)")
        self.deriv_spins[1].setToolTip("Gap: distance in data points of the difference")
        self.deriv_spins[2].setToolTip("First smoothing: moving average over this many points (1 = none)")
        self.deriv_spins[3].setToolTip("Second smoothing: moving average over this many points (1 = none)")
        box_layout.addLayout(self.param_form)
        self.description = QLabel()
        self.description.setWordWrap(True)
        self.description.setStyleSheet("color: palette(mid);")
        box_layout.addWidget(self.description)
        layout.addWidget(self.param_box)

        self.set_steps(self._load(), emit=False)
        if self.list.count():
            self.list.setCurrentRow(0)

    # ------------------------------------------------------------------ state
    def steps(self) -> list[Step]:
        """All methods in their current order (also the unchecked ones)."""
        out = []
        for i in range(self.list.count()):
            item = self.list.item(i)
            kind, params = item.data(STEP_ROLE)
            out.append(Step(kind, item.checkState() == Qt.Checked, list(params)))
        return out

    def active_steps(self) -> list[Step]:
        return [s for s in self.steps() if s.enabled]

    def set_steps(self, steps: list[Step], emit: bool = True) -> None:
        row = max(self.list.currentRow(), 0)
        self._updating = True
        self.list.clear()
        for step in steps:
            item = QListWidgetItem()
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled)
            item.setCheckState(Qt.Checked if step.enabled else Qt.Unchecked)
            item.setData(STEP_ROLE, (step.kind, list(step.params)))
            item.setText(step.label())
            item.setToolTip(DESCRIPTIONS[step.kind])
            self.list.addItem(item)
        self._updating = False
        self.list.setCurrentRow(min(row, self.list.count() - 1))
        self._show_parameters()
        self._commit(emit)

    def uncheck_all(self) -> None:
        self._updating = True
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.Unchecked)
        self._updating = False
        self._commit()

    def move_current(self, delta: int) -> None:
        row = self.list.currentRow()
        new = row + delta
        if row < 0 or not 0 <= new < self.list.count():
            return
        self._updating = True
        item = self.list.takeItem(row)
        self.list.insertItem(new, item)
        self.list.setCurrentRow(new)
        self._updating = False
        self._commit()

    # -------------------------------------------------------------- parameters
    def _show_parameters(self) -> None:
        while self.param_form.rowCount():
            row = self.param_form.takeRow(0)  # keeps the spin boxes alive
            if row.labelItem is not None and row.labelItem.widget() is not None:
                label = row.labelItem.widget()
                label.hide()
                label.deleteLater()
        for w in [self.detrend_order, *self.deriv_spins]:
            w.hide()
        item = self.list.currentItem()
        self._update_buttons()
        if item is None:
            self.param_box.setTitle("Parameters")
            self.description.setText("")
            return
        kind, params = item.data(STEP_ROLE)
        self.param_box.setTitle(f"Parameters - {NAMES[kind]}")
        self._updating = True
        if kind == DETREND:
            self.detrend_order.setValue(params[0])
            self.param_form.addRow("Order:", self.detrend_order)
            self.detrend_order.show()
        elif kind == DERIVATIVE:
            for label, spin, value in zip(DERIVATIVE_LABELS, self.deriv_spins, params):
                spin.setValue(value)
                self.param_form.addRow(label + ":", spin)
                spin.show()
        self._updating = False
        self.description.setText(DESCRIPTIONS[kind] if kind in (DETREND, DERIVATIVE)
                                 else DESCRIPTIONS[kind] + "\n\nNo parameters.")

    def _on_param_changed(self) -> None:
        if self._updating:
            return
        item = self.list.currentItem()
        if item is None:
            return
        kind, _ = item.data(STEP_ROLE)
        if kind == DETREND:
            params = [self.detrend_order.value()]
        elif kind == DERIVATIVE:
            params = [s.value() for s in self.deriv_spins]
        else:
            return
        self._updating = True
        item.setData(STEP_ROLE, (kind, params))
        item.setText(Step(kind, True, params).label())
        self._updating = False
        if item.checkState() == Qt.Checked:
            self._commit()
        else:
            self._save()

    def _update_buttons(self) -> None:
        row = self.list.currentRow()
        self.btn_up.setEnabled(row > 0)
        self.btn_down.setEnabled(0 <= row < self.list.count() - 1)

    # ------------------------------------------------------------------ events
    def _on_item_changed(self, _item) -> None:
        if not self._updating:
            self._commit()

    def _on_order_changed(self) -> None:
        if not self._updating:
            self._update_buttons()
            self._commit()

    def _commit(self, emit: bool = True) -> None:
        self._save()
        if emit:
            self.changed.emit()

    # ---------------------------------------------------------------- settings
    def _save(self) -> None:
        data = [[s.kind, s.enabled, s.params] for s in self.steps()]
        QSettings().setValue(SETTINGS_KEY, json.dumps(data))

    @staticmethod
    def _load() -> list[Step]:
        try:
            data = json.loads(QSettings().value(SETTINGS_KEY, "") or "[]")
            steps = []
            for kind, enabled, params in data:
                if kind in KINDS and kind not in [s.kind for s in steps] \
                        and len(params) == len(DEFAULT_PARAMS[kind]):
                    steps.append(Step(kind, bool(enabled), [int(p) for p in params]))
        except (ValueError, TypeError):
            steps = []
        known = {s.kind for s in steps}
        steps += [s for s in default_steps() if s.kind not in known]
        return steps
