"""Dialogs of the Edit > Select menu."""

from __future__ import annotations

import re

import numpy as np
import pandas as pd
from PySide6.QtCore import QDateTime, QRegularExpression, QStringListModel, Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QGridLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
)

from spectra_workshop.core.column_types import ColumnType
from spectra_workshop.core.formats import parse_dates

DATE_FORMAT = "yyyy-MM-dd HH:mm:ss"

# Numbers and ranges separated by commas or semicolons, e.g. "3, 5, 7-23".
_ALLOWED = QRegularExpression(r"[0-9,;\s\-]*")
_TOKEN = re.compile(r"^(\d+)(?:\s*-\s*(\d+))?$")


def parse_row_ranges(text: str, row_count: int) -> list[int]:
    """'3,5,7-23' -> zero-based row indices [2, 4, 6, ..., 22], sorted, without duplicates.

    The numbers are the row numbers shown in the table (starting with 1).
    Raises ValueError with a readable message for invalid input.
    """
    rows: set[int] = set()
    for part in re.split(r"[,;]", text):
        part = part.strip()
        if not part:
            continue
        match = _TOKEN.match(part)
        if match is None:
            raise ValueError(f"'{part}' is not a row number or a range like 7-23.")
        first = int(match.group(1))
        last = int(match.group(2)) if match.group(2) else first
        if first > last:
            first, last = last, first
        if first < 1 or last > row_count:
            raise ValueError(f"'{part}' is outside the table: rows 1 to {row_count} exist.")
        rows.update(range(first - 1, last))
    if not rows:
        raise ValueError("Please enter at least one row number.")
    return sorted(rows)


class SelectByRowIndexDialog(QDialog):
    """Asks for row numbers like '3,5,7-23' and returns the zero-based rows."""

    def __init__(self, row_count: int, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Select by Row Index")
        self._row_count = row_count
        self.rows: list[int] = []

        info = QLabel(
            "Enter the numbers of the rows (samples) to select, as shown in the row header.\n\n"
            "• Separate single rows with commas: 3, 5, 9\n"
            "• Enter a range with a hyphen: 7-23 selects rows 7 to 23\n"
            "• Both can be combined: 3,5,7-23\n\n"
            f"The table has rows 1 to {row_count}.",
            self,
        )
        info.setWordWrap(True)

        self.edit = QLineEdit(self)
        self.edit.setPlaceholderText("e.g. 3,5,7-23")
        self.edit.setValidator(QRegularExpressionValidator(_ALLOWED, self.edit))

        self.add_box = QCheckBox("Add to the current selection", self)
        self.add_box.setToolTip("Unchecked: the current selection is replaced")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(info)
        layout.addWidget(self.edit)
        layout.addWidget(self.add_box)
        layout.addWidget(buttons)
        self.setMinimumWidth(380)

    @property
    def add_to_selection(self) -> bool:
        return self.add_box.isChecked()

    def accept(self) -> None:
        try:
            self.rows = parse_row_ranges(self.edit.text(), self._row_count)
        except ValueError as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc))
            self.edit.setFocus()
            return
        super().accept()


# ---------------------------------------------------------------- Sample Infos
def wildcard_to_regex(pattern: str, match_case: bool = False) -> re.Pattern:
    """'A_003*' -> regex. * = any text (also none), ? = one character, # = one digit.

    The whole value must match the pattern (like a file search).
    """
    parts = []
    for char in pattern:
        if char == "*":
            parts.append(".*")
        elif char == "?":
            parts.append(".")
        elif char == "#":
            parts.append(r"\d")
        else:
            parts.append(re.escape(char))
    flags = re.DOTALL if match_case else re.DOTALL | re.IGNORECASE
    return re.compile("".join(parts), flags)


def _to_qdatetime(value: pd.Timestamp) -> QDateTime:
    return QDateTime.fromString(value.strftime("%Y-%m-%d %H:%M:%S"), DATE_FORMAT)


class SelectBySampleInfosDialog(QDialog):
    """Select samples whose Sample ID or categorical value matches a pattern
    (wildcards * ? #) and/or whose date lies in a range."""

    def __init__(self, window, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Select by Sample Infos")
        self.rows: list[int] = []
        model = window.model
        self._row_count = model.rowCount()

        # The list: first column (Sample Number / Sample ID), then the categorical columns.
        self._texts: list[list[str]] = []
        self._date_columns: list[pd.Series] = []
        self.column_list = QListWidget(self)
        self.date_combo = QComboBox(self)
        for col, col_type in enumerate(window.column_types):
            name = str(window.df.columns[col])
            values = window.df.iloc[:, col]
            if col == 0 or (col_type == ColumnType.CATEGORY and not model.is_bool_column(col)):
                self.column_list.addItem(name)
                self._texts.append([model._format(v) for v in values])
            elif col_type == ColumnType.DATETIME:
                dates = parse_dates(values)
                if dates.notna().any():
                    self.date_combo.addItem(name)
                    self._date_columns.append(dates)

        info = QLabel(
            "Choose the sample information in the list and enter the value to select next to it.\n"
            "Wildcards:   *  any text   ·   ?  any single character   ·   #  any single digit\n"
            "Examples:   A_003*   ·   A_0031?   ·   Sample ###",
            self,
        )
        info.setWordWrap(True)

        # --- column list and value
        self.column_list.setMaximumHeight(170)
        self.pattern_edit = QLineEdit(self)
        self.pattern_edit.setPlaceholderText("e.g. A_003*")
        self.pattern_edit.setClearButtonEnabled(True)
        self._values_model = QStringListModel(self)
        self.completer = QCompleter(self._values_model, self)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchContains)
        self.pattern_edit.setCompleter(self.completer)
        self.case_box = QCheckBox("Match case", self)

        value_side = QVBoxLayout()
        value_side.addWidget(self.pattern_edit)
        value_side.addWidget(self.case_box)
        value_side.addStretch()
        pattern_row = QGridLayout()
        pattern_row.addWidget(QLabel("Sample information:", self), 0, 0)
        pattern_row.addWidget(QLabel("Value:", self), 0, 1)
        pattern_row.addWidget(self.column_list, 1, 0)
        pattern_row.addLayout(value_side, 1, 1)
        pattern_row.setColumnStretch(0, 1)
        pattern_row.setColumnStretch(1, 1)

        # --- date range
        self.date_group = QGroupBox("Date range", self)
        self.date_group.setCheckable(True)
        self.date_group.setChecked(False)
        self.date_from = QDateTimeEdit(self)
        self.date_to = QDateTimeEdit(self)
        for edit in (self.date_from, self.date_to):
            edit.setDisplayFormat(DATE_FORMAT)
            edit.setCalendarPopup(True)
        form = QFormLayout(self.date_group)
        form.addRow("Column:", self.date_combo)
        form.addRow("From:", self.date_from)
        form.addRow("To:", self.date_to)
        if not self._date_columns:
            self.date_group.setEnabled(False)
            self.date_group.setTitle("Date range (the table has no Date/Time column)")

        self.add_box = QCheckBox("Add to the current selection", self)
        self.add_box.setToolTip("Unchecked: the current selection is replaced")
        self.count_label = QLabel(self)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(info)
        layout.addLayout(pattern_row)
        layout.addWidget(self.date_group)
        layout.addWidget(self.add_box)
        layout.addWidget(self.count_label)
        layout.addWidget(buttons)
        self.setMinimumWidth(540)

        self.column_list.currentRowChanged.connect(self._column_changed)
        self.date_combo.currentIndexChanged.connect(self._date_column_changed)
        self.pattern_edit.textChanged.connect(self._update_count)
        self.case_box.toggled.connect(self._update_count)
        self.date_group.toggled.connect(self._update_count)
        self.date_from.dateTimeChanged.connect(self._update_count)
        self.date_to.dateTimeChanged.connect(self._update_count)
        if self.column_list.count():
            self.column_list.setCurrentRow(0)  # default: the first entry
        if self._date_columns:
            self._date_column_changed(0)
        self._update_count()
        self.pattern_edit.setFocus()

    @property
    def add_to_selection(self) -> bool:
        return self.add_box.isChecked()

    def _column_changed(self, index: int) -> None:
        if index >= 0:
            # Suggestions while typing: the values of the chosen column.
            self._values_model.setStringList(sorted({v for v in self._texts[index] if v}, key=str.lower))
        self._update_count()

    def _date_column_changed(self, index: int) -> None:
        if index < 0:
            return
        dates = self._date_columns[index].dropna()
        for edit in (self.date_from, self.date_to):
            edit.blockSignals(True)
        self.date_from.setDateTime(_to_qdatetime(dates.min().floor("s")))
        self.date_to.setDateTime(_to_qdatetime(dates.max().ceil("s")))
        for edit in (self.date_from, self.date_to):
            edit.blockSignals(False)
        self._update_count()

    def _matching_mask(self) -> np.ndarray | None:
        """Rows that meet all active conditions; None if no condition is set."""
        mask = None
        pattern = self.pattern_edit.text().strip()
        index = self.column_list.currentRow()
        if pattern and index >= 0:
            regex = wildcard_to_regex(pattern, self.case_box.isChecked())
            mask = np.array([regex.fullmatch(v.strip()) is not None for v in self._texts[index]], dtype=bool)
        if self.date_group.isEnabled() and self.date_group.isChecked():
            dates = self._date_columns[self.date_combo.currentIndex()]
            start = pd.Timestamp(self.date_from.dateTime().toString(Qt.ISODate))
            stop = pd.Timestamp(self.date_to.dateTime().toString(Qt.ISODate))
            in_range = ((dates >= start) & (dates <= stop)).to_numpy(dtype=bool)
            mask = in_range if mask is None else mask & in_range
        return mask

    def _update_count(self, *_) -> None:
        mask = self._matching_mask()
        if mask is None:
            self.count_label.setText("Enter a value and/or check the date range.")
        else:
            self.count_label.setText(f"{int(mask.sum())} of {self._row_count} samples match.")

    def accept(self) -> None:
        mask = self._matching_mask()
        if mask is None:
            QMessageBox.warning(self, self.windowTitle(), "Please enter a value and/or check the date range.")
            self.pattern_edit.setFocus()
            return
        if not mask.any():
            QMessageBox.information(self, self.windowTitle(), "No sample matches.")
            return
        self.rows = [int(r) for r in np.flatnonzero(mask)]
        super().accept()


# ----------------------------------------------------- Ith / Random Samples
class _SpinSelectDialog(QDialog):
    """Base of the small dialogs: explanation, number fields, add box, OK/Cancel."""

    def __init__(self, title: str, text: str, row_count: int, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self._row_count = row_count
        self.rows: list[int] = []
        info = QLabel(text + f"\n\nThe table has {row_count} samples.", self)
        info.setWordWrap(True)
        self.form = QFormLayout()
        self.add_box = QCheckBox("Add to the current selection", self)
        self.add_box.setToolTip("Unchecked: the current selection is replaced")
        self.count_label = QLabel(self)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(info)
        layout.addLayout(self.form)
        layout.addWidget(self.add_box)
        layout.addWidget(self.count_label)
        layout.addWidget(buttons)
        self.setMinimumWidth(380)

    def _spin(self, label: str, value: int, maximum: int) -> QSpinBox:
        spin = QSpinBox(self)
        spin.setRange(1, max(1, maximum))
        spin.setValue(min(value, spin.maximum()))
        spin.valueChanged.connect(self._update_count)
        self.form.addRow(label, spin)
        return spin

    @property
    def add_to_selection(self) -> bool:
        return self.add_box.isChecked()

    def _update_count(self, *_) -> None:
        self.count_label.setText(f"{self._count()} of {self._row_count} samples will be selected.")

    def _count(self) -> int:
        raise NotImplementedError


class SelectIthSampleDialog(_SpinSelectDialog):
    """Every i-th sample: start position and interval (row numbers start with 1)."""

    def __init__(self, row_count: int, parent=None) -> None:
        super().__init__(
            "Select Ith Sample",
            "Selects every i-th sample, beginning at the starting position.\n"
            "Example: Starting Position 2 and Sample Interval 3 selects rows 2, 5, 8, 11, ...",
            row_count, parent)
        self.start_spin = self._spin("Starting Position:", 1, row_count)
        self.interval_spin = self._spin("Sample Interval:", 2, row_count)
        self._update_count()

    def _selected(self) -> list[int]:
        return list(range(self.start_spin.value() - 1, self._row_count, self.interval_spin.value()))

    def _count(self) -> int:
        return len(self._selected())

    def accept(self) -> None:
        self.rows = self._selected()
        super().accept()


class SelectRandomSamplesDialog(_SpinSelectDialog):
    """A number of samples chosen at random (each sample at most once)."""

    def __init__(self, row_count: int, parent=None) -> None:
        super().__init__(
            "Select Random Samples",
            "Selects the given number of samples at random. Each sample is chosen at most once.",
            row_count, parent)
        self.number_spin = self._spin("Number of samples:", max(1, row_count // 10), row_count)
        self._update_count()

    def _count(self) -> int:
        return self.number_spin.value()

    def accept(self) -> None:
        rng = np.random.default_rng()
        self.rows = sorted(int(r) for r in rng.choice(self._row_count, self.number_spin.value(), replace=False))
        super().accept()
