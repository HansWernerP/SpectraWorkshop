"""Edit > Average: average samples with the same number, or groups of consecutive samples."""

from __future__ import annotations

import numpy as np
import pandas as pd
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
)

from spectra_workshop.core.column_types import ColumnType

AVERAGE_BY_NUMBER = "number"
AVERAGE_GROUPS = "groups"

# Groups whose numeric values are averaged. All other columns (Sample ID, categorical
# values, date/time, ...) take the value of the first sample of each group.
AVERAGED_TYPES = (ColumnType.SPECTRA, ColumnType.REFERENCE, ColumnType.ESTIMATE, ColumnType.MD_VALUE)


def average_groups(df: pd.DataFrame, column_types: list[ColumnType], groups: list[list[int]]) -> pd.DataFrame:
    """One row per group: mean of the numeric measured values, first value of the rest."""
    first = [g[0] for g in groups]
    firsts = df.iloc[first].reset_index(drop=True)
    columns = {}
    for col, col_type in enumerate(column_types):
        dtype = df.dtypes.iloc[col]
        if col_type in AVERAGED_TYPES and pd.api.types.is_numeric_dtype(dtype) \
                and not pd.api.types.is_bool_dtype(dtype):
            values = df.iloc[:, col].to_numpy(dtype=float)
            columns[col] = [np.nanmean(values[g]) if np.isfinite(values[g]).any() else np.nan for g in groups]
        else:
            columns[col] = firsts.iloc[:, col]
    result = pd.DataFrame(columns)  # positions as keys: duplicate column names stay possible
    result.columns = df.columns
    return result


def build_groups(df: pd.DataFrame, rows: list[int], mode: str, size: int = 2) -> list[list[int]]:
    """Rows to average together, in the order of the table.

    AVERAGE_BY_NUMBER: all samples with the same value in the first column.
    AVERAGE_GROUPS: consecutive samples, `size` per group (the last group may be smaller).
    """
    if mode == AVERAGE_GROUPS:
        return [rows[i:i + size] for i in range(0, len(rows), size)]
    groups: dict[str, list[int]] = {}
    first_col = df.iloc[:, 0]
    for r in rows:
        value = first_col.iat[r]
        key = "" if pd.isna(value) else str(value).strip()
        groups.setdefault(key, []).append(r)
    return list(groups.values())


class AverageDialog(QDialog):
    """Asks how to average and the name of the new data set."""

    def __init__(self, window, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Average")
        self._df = window.df
        ignored = set(window.ignored_rows())
        self._all_rows = list(range(window.model.rowCount()))
        self._used_rows = [r for r in self._all_rows if r not in ignored]
        first_name = str(window.df.columns[0])

        # --- mode
        mode_box = QGroupBox("Average", self)
        self.by_number = QRadioButton(f"Average samples with same “{first_name}”", mode_box)
        self.by_number.setToolTip(f"All samples with the same value in the column '{first_name}' "
                                  "become one averaged sample")
        self.by_group = QRadioButton("Average group", mode_box)
        self.by_group.setToolTip("Consecutive samples are averaged in groups of the given size")
        self.by_number.setChecked(True)
        self._modes = QButtonGroup(self)
        self._modes.addButton(self.by_number)
        self._modes.addButton(self.by_group)
        self.size_spin = QSpinBox(mode_box)
        self.size_spin.setRange(2, max(2, len(self._all_rows)))
        self.size_spin.setValue(2)
        size_row = QHBoxLayout()
        size_row.setContentsMargins(24, 0, 0, 0)
        size_row.addWidget(QLabel("Group size:", mode_box))
        size_row.addWidget(self.size_spin)
        size_row.addStretch()
        mode_layout = QVBoxLayout(mode_box)
        mode_layout.addWidget(self.by_number)
        mode_layout.addWidget(self.by_group)
        mode_layout.addLayout(size_row)

        self.exclude_box = QCheckBox(f"Leave out the ignored samples ({len(ignored)})", self)
        self.exclude_box.setChecked(True)
        self.exclude_box.setVisible(bool(ignored))

        info = QLabel(
            "The spectra and the reference, estimated and MD values are averaged. The other "
            "columns (e.g. sample information, date) take the value of the first sample of each group.",
            self,
        )
        info.setWordWrap(True)

        # --- name of the new data set
        self.name_edit = QLineEdit(f"{window.windowTitle().rsplit('.', 1)[0]} - Averaged", self)
        name_form = QFormLayout()
        name_form.addRow("Name of the new data set:", self.name_edit)

        self.count_label = QLabel(self)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(mode_box)
        layout.addWidget(self.exclude_box)
        layout.addWidget(info)
        layout.addLayout(name_form)
        layout.addWidget(self.count_label)
        layout.addWidget(buttons)
        self.setMinimumWidth(460)

        self.by_number.toggled.connect(self._update)
        self.size_spin.valueChanged.connect(self._update)
        self.exclude_box.toggled.connect(self._update)
        self._update()
        self.name_edit.selectAll()
        self.name_edit.setFocus()

    @property
    def mode(self) -> str:
        return AVERAGE_GROUPS if self.by_group.isChecked() else AVERAGE_BY_NUMBER

    @property
    def name(self) -> str:
        return self.name_edit.text().strip()

    def rows(self) -> list[int]:
        """The samples to average (without the ignored ones if so chosen)."""
        return self._used_rows if self.exclude_box.isChecked() else self._all_rows

    def groups(self) -> list[list[int]]:
        return build_groups(self._df, self.rows(), self.mode, self.size_spin.value())

    def _update(self, *_) -> None:
        self.size_spin.setEnabled(self.by_group.isChecked())
        rows, groups = self.rows(), self.groups()
        text = f"{len(rows)} samples → {len(groups)} averaged samples."
        if self.mode == AVERAGE_GROUPS and rows and len(rows) % self.size_spin.value():
            text += f" The last group has only {len(rows) % self.size_spin.value()} sample(s)."
        self.count_label.setText(text)

    def accept(self) -> None:
        if not self.name:
            QMessageBox.warning(self, self.windowTitle(), "Please enter a name for the new data set.")
            self.name_edit.setFocus()
            return
        if not self.rows():
            QMessageBox.warning(self, self.windowTitle(), "There are no samples to average.")
            return
        super().accept()
