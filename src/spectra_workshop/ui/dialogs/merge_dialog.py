"""Edit > Merge: add the samples of other data sets with the same spectral range."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from spectra_workshop.core.column_types import WINISI_RAW_ATTR, ColumnType

LEAVE_OUT = "(leave out)"


def _spectral_x(window) -> np.ndarray | None:
    xs = [float(str(window.df.columns[i]).strip())
          for i, t in enumerate(window.column_types) if t == ColumnType.SPECTRA]
    return np.array(xs) if xs else None


def same_range(a, b) -> bool:
    """True if both tables have the same spectral axis (or both have no spectra)."""
    xa, xb = _spectral_x(a), _spectral_x(b)
    if xa is None or xb is None:
        return xa is None and xb is None
    return xa.shape == xb.shape and np.allclose(xa, xb, rtol=0, atol=1e-6 * max(1.0, np.abs(xa).max()))


def _norm(name) -> str:
    """'Protein ' and 'protein' are the same column for the suggestions."""
    return " ".join(str(name).split()).casefold()


def _ignored_col(window) -> int | None:
    for col, t in enumerate(window.column_types):
        if t == ColumnType.IGNORED and window.model.is_bool_column(col):
            return col
    return None


@dataclass
class MergeSource:
    window: object
    # Column position in the source -> name in the merged table (LEAVE_OUT = not merged).
    names: dict[int, str] = field(default_factory=dict)


def automatic_names(target, source) -> dict[int, str]:
    """Columns that join the target without asking: Sample ID, spectra, exact names, Ignored."""
    names: dict[int, str] = {0: str(target.df.columns[0])}
    target_spectra = [i for i, t in enumerate(target.column_types) if t == ColumnType.SPECTRA]
    source_spectra = [i for i, t in enumerate(source.column_types) if t == ColumnType.SPECTRA]
    for s, t in zip(source_spectra, target_spectra):
        names[s] = target.df.columns[t]
    target_ignored, source_ignored = _ignored_col(target), _ignored_col(source)
    if source_ignored is not None and target_ignored is not None:
        names[source_ignored] = str(target.df.columns[target_ignored])
    target_names = {str(c) for c in target.df.columns}
    for col, name in enumerate(source.df.columns):
        if col not in names and str(name) in target_names:
            names[col] = str(name)
    return names


def suggested_name(target, name) -> str:
    """Name of a target column that differs only in case/spaces, else the column's own name."""
    for target_name in target.df.columns:
        if _norm(target_name) == _norm(name):
            return str(target_name)
    return str(name)


def merge_tables(target, sources: list[MergeSource], at_start: bool):
    """Merged table: (DataFrame, column types, hidden flags, WinISI raw bytes or None)."""
    target_df = target.df
    columns = list(target_df.columns)
    types = {str(c): t for c, t in zip(target_df.columns, target.column_types)}
    hidden = {str(c): target.is_column_hidden(i) for i, c in enumerate(target_df.columns)}
    frames = []
    for src in sources:
        df = src.window.df
        keep = [c for c in range(df.shape[1]) if src.names.get(c, LEAVE_OUT) != LEAVE_OUT]
        part = df.iloc[:, keep].copy()
        part.columns = [src.names[c] for c in keep]
        for c in keep:
            name = src.names[c]
            if str(name) not in types:  # a new column of the merged table
                types[str(name)] = src.window.column_types[c]
                hidden[str(name)] = False
                columns.append(name)
        frames.append(part.reset_index(drop=True))
    target_part = target_df.reset_index(drop=True)
    parts = frames + [target_part] if at_start else [target_part] + frames
    merged = pd.concat(parts, ignore_index=True, sort=False).reindex(columns=columns)
    for i, name in enumerate(merged.columns):
        if types[str(name)] == ColumnType.IGNORED or (
                i < target_df.shape[1] and pd.api.types.is_bool_dtype(target_df.dtypes.iloc[i])):
            # Samples of a table without this flag column are not ignored.
            merged.isetitem(i, merged.iloc[:, i].fillna(False).astype(bool))
    return (merged, [types[str(c)] for c in merged.columns], [hidden[str(c)] for c in merged.columns],
            _merged_raw(target, [s.window for s in sources], at_start))


def _merged_raw(target, windows, at_start: bool):
    """WinISI sample headers of all tables, if every table has them (else None)."""
    order = windows + [target] if at_start else [target] + windows
    raws = [w.source_attrs.get(WINISI_RAW_ATTR) for w in order]
    if not all(raws) or any(len(r.get("samples", [])) != w.model.rowCount() for r, w in zip(raws, order)):
        return None
    merged = dict(target.source_attrs[WINISI_RAW_ATTR])
    merged["samples"] = [s for r in raws for s in r["samples"]]
    tails = [r.get("tail", "") for r in raws]
    aligned = all(len(t) == 32 * len(r["samples"]) for t, r in zip(tails, raws))
    merged["tail"] = "".join(tails) if aligned else ""
    return merged


class MergeDialog(QDialog):
    """Choose the data sets to merge, where to put them and how their columns are named."""

    def __init__(self, target, windows, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Merge into '{target.windowTitle()}'")
        self.target = target
        self.candidates = [w for w in windows if w is not target and same_range(target, w)]
        other = sum(1 for w in windows if w is not target) - len(self.candidates)

        axis = target.spectral_axis()
        range_text = f"spectral range {axis.range_text()}" if axis else "no spectra"
        info = QLabel(f"Data sets with the same range as '{target.windowTitle()}' ({range_text}):", self)
        info.setWordWrap(True)
        self.set_list = QListWidget(self)
        self.set_list.setMaximumHeight(150)
        for w in self.candidates:
            item = QListWidgetItem(f"{w.windowTitle()}   ({w.model.rowCount()} samples)")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.set_list.addItem(item)
        note = QLabel(f"{other} other data set(s) have a different range and cannot be merged." if other else "",
                      self)
        note.setVisible(bool(other))
        note.setStyleSheet("color: gray;")

        position_box = QGroupBox("Position of the merged samples", self)
        self.at_start = QRadioButton(f"At the beginning of '{target.windowTitle()}'", position_box)
        self.at_end = QRadioButton(f"At the end of '{target.windowTitle()}'", position_box)
        self.at_end.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.at_start)
        group.addButton(self.at_end)
        pos_layout = QHBoxLayout(position_box)
        pos_layout.addWidget(self.at_start)
        pos_layout.addWidget(self.at_end)

        names_box = QGroupBox("Column names", self)
        names_info = QLabel(
            "Columns of the chosen data sets whose name does not exist in the current data set. "
            "Choose the column they belong to, type a new name, or leave them out. Columns with "
            "the same name, the first column and the spectra are merged automatically.", names_box)
        names_info.setWordWrap(True)
        self.names_table = QTableWidget(0, 3, names_box)
        self.names_table.setHorizontalHeaderLabels(["Data Set", "Column", "Name in Merged Data Set"])
        self.names_table.verticalHeader().setVisible(False)
        self.names_table.setSelectionMode(QAbstractItemView.NoSelection)
        header = self.names_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        names_layout = QVBoxLayout(names_box)
        names_layout.addWidget(names_info)
        names_layout.addWidget(self.names_table)

        self.count_label = QLabel(self)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(info)
        layout.addWidget(self.set_list)
        layout.addWidget(note)
        layout.addWidget(position_box)
        layout.addWidget(names_box, 1)
        layout.addWidget(self.count_label)
        layout.addWidget(buttons)
        self.resize(640, 620)

        self._rows: list[tuple[object, int, QComboBox]] = []  # (window, column, combo) per table row
        self.set_list.itemChanged.connect(self._fill_names)
        self._fill_names()

    def chosen_windows(self) -> list:
        return [w for i, w in enumerate(self.candidates)
                if self.set_list.item(i).checkState() == Qt.Checked]

    def _fill_names(self, *_) -> None:
        # Keep what the user already chose for sets that stay checked.
        previous = {(id(w), col): combo.currentText() for w, col, combo in self._rows}
        self.names_table.setRowCount(0)
        self._rows = []
        target_names = [str(c) for c, t in zip(self.target.df.columns, self.target.column_types)
                        if t != ColumnType.SPECTRA]
        highlight = QBrush(QColor("#FFF5BA"))
        for w in self.chosen_windows():
            auto = automatic_names(self.target, w)
            for col, name in enumerate(w.df.columns):
                if col in auto:
                    continue
                row = self.names_table.rowCount()
                self.names_table.insertRow(row)
                set_item = QTableWidgetItem(w.windowTitle())
                col_item = QTableWidgetItem(str(name))
                col_item.setToolTip(f"Group: {w.column_types[col].label}")
                for table_col, item in enumerate((set_item, col_item)):
                    item.setFlags(Qt.ItemIsEnabled)
                    self.names_table.setItem(row, table_col, item)
                combo = QComboBox(self.names_table)
                combo.setEditable(True)
                combo.setInsertPolicy(QComboBox.NoInsert)
                combo.addItems(target_names + [LEAVE_OUT])
                suggestion = previous.get((id(w), col), suggested_name(self.target, name))
                combo.setCurrentText(suggestion)
                if suggestion != str(name) and suggestion != LEAVE_OUT:
                    col_item.setBackground(highlight)
                    col_item.setToolTip(f"{col_item.toolTip()}\nSuggested: merge into '{suggestion}'")
                self.names_table.setCellWidget(row, 2, combo)
                self._rows.append((w, col, combo))
        chosen = self.chosen_windows()
        n = sum(w.model.rowCount() for w in chosen)
        self.count_label.setText(
            f"{self.target.model.rowCount()} + {n} samples = {self.target.model.rowCount() + n} samples."
            if chosen else "Check the data sets to merge.")

    def sources(self) -> list[MergeSource]:
        result = []
        for w in self.chosen_windows():
            names = automatic_names(self.target, w)
            for win, col, combo in self._rows:
                if win is w:
                    names[col] = combo.currentText().strip() or LEAVE_OUT
            result.append(MergeSource(w, names))
        return result

    def accept(self) -> None:
        sources = self.sources()
        if not sources:
            QMessageBox.warning(self, self.windowTitle(), "Please check at least one data set.")
            return
        spectra_names = {str(c) for c, t in zip(self.target.df.columns, self.target.column_types)
                         if t == ColumnType.SPECTRA}
        for src in sources:
            used: dict[str, int] = {}
            for col, name in src.names.items():
                if name == LEAVE_OUT:
                    continue
                kind = src.window.column_types[col]
                if str(name) in spectra_names and kind != ColumnType.SPECTRA:
                    QMessageBox.warning(self, self.windowTitle(),
                                        f"'{name}' is a spectra column; choose another name for "
                                        f"'{src.window.df.columns[col]}' of '{src.window.windowTitle()}'.")
                    return
                if str(name) in used:
                    other = src.window.df.columns[used[str(name)]]
                    QMessageBox.warning(
                        self, self.windowTitle(),
                        f"In '{src.window.windowTitle()}' the columns '{other}' and "
                        f"'{src.window.df.columns[col]}' would both become '{name}'.\n"
                        "Please choose different names or leave one out.")
                    return
                used[str(name)] = col
        super().accept()
