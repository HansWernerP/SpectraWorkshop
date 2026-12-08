"""Qt table model that exposes a pandas DataFrame to Qt views."""

from __future__ import annotations

import math

import numpy as np

import pandas as pd
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont

from spectra_workshop.core.column_types import COLLAPSED_HEADER, COLLAPSED_SEPARATOR, ColumnType
from spectra_workshop.core.formats import format_column

IGNORED_HEADER = "ign."  # short header text of the Ignored column


class DataFrameModel(QAbstractTableModel):
    """Table model backed by a pandas DataFrame.

    Values are read-only, except boolean columns: they show a checkbox the user can toggle.

    If the frame has spectra, the model has one extra column at the end (logical index
    df.shape[1]): the "collapsed" spectrum of each row as one comma separated text.
    The view shows either that column or the single spectra columns.
    """

    value_changed = Signal(int, int)  # row, column

    def __init__(self, df: pd.DataFrame, column_types: list[ColumnType] | None = None, parent=None) -> None:
        super().__init__(parent)
        self._df = df
        # Cache the columns as numpy arrays: much faster than df.iat per cell.
        self._columns = [df.iloc[:, i].to_numpy() for i in range(df.shape[1])]
        self._bool = [pd.api.types.is_bool_dtype(df.dtypes.iloc[i]) for i in range(df.shape[1])]
        self._types = column_types or [None] * df.shape[1]
        self._brushes = [QBrush(QColor(t.color)) if t else None for t in self._types]
        self._text_brush = QBrush(QColor("black"))  # stays readable on light colors in dark mode
        self._spectra_brush = QBrush(QColor(ColumnType.SPECTRA.color))
        self._strike_font = QFont()
        self._strike_font.setStrikeOut(True)
        self._formats: dict = {}  # ColumnType -> NumberFormat/DateFormat for the display
        self._display: dict[int, list[str]] = {}  # column -> formatted texts (cache)
        self._update_ignored_rows()
        self._update_spectra_range()

    def set_formats(self, formats: dict) -> None:
        """Display formats per column group (None or missing = shown as stored)."""
        self._formats = {g: f for g, f in formats.items() if f is not None}
        self._display.clear()
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1),
                                  [Qt.DisplayRole])

    def display_text(self, row: int, column: int) -> str | None:
        """Formatted text of a cell; None if its group has no format."""
        fmt = self._formats.get(self._types[column])
        if fmt is None or self._bool[column]:
            return None
        texts = self._display.get(column)
        if texts is None:
            texts = self._display[column] = format_column(self._columns[column], fmt)
        return texts[row]

    def set_frame(self, df: pd.DataFrame, column_types: list[ColumnType]) -> None:
        """Replace all data, e.g. after rows were deleted or for undo/redo."""
        self.beginResetModel()
        self._df = df
        self._columns = [df.iloc[:, i].to_numpy() for i in range(df.shape[1])]
        self._bool = [pd.api.types.is_bool_dtype(df.dtypes.iloc[i]) for i in range(df.shape[1])]
        self._types[:] = list(column_types)  # in place: the list is shared with the window
        self._brushes = [QBrush(QColor(t.color)) if t else None for t in self._types]
        self._display.clear()
        self._update_ignored_rows()
        self._update_spectra_range()
        self.endResetModel()

    def set_bool_column(self, column: int, values) -> None:
        """Set all values of a boolean column (e.g. the Ignored flags) and repaint."""
        self._df.iloc[:, column] = np.asarray(values, dtype=bool)
        self._columns[column] = self._df.iloc[:, column].to_numpy()
        self._update_ignored_rows()
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1),
                                  [Qt.CheckStateRole, Qt.FontRole])

    # ------------------------------------------------------------ ignored rows
    def _update_ignored_rows(self) -> None:
        """Rows checked in a column of the Ignored group; they are shown struck through."""
        mask = np.zeros(self._df.shape[0], dtype=bool)
        for col, col_type in enumerate(self._types):
            if col_type == ColumnType.IGNORED and self._bool[col]:
                mask |= self._columns[col].astype(bool)
        self._ignored_rows = mask

    def is_row_ignored(self, row: int) -> bool:
        return bool(self._ignored_rows[row])

    # ------------------------------------------------------- collapsed spectra
    def _update_spectra_range(self) -> None:
        """Find the run of spectra columns; reset the collapsed text cache."""
        cols = [i for i, t in enumerate(self._types) if t == ColumnType.SPECTRA]
        self._spectra_range = (cols[0], cols[-1] + 1) if cols else None
        self._spectra_matrix = None
        self._collapsed_cache: dict[int, str] = {}

    @property
    def spectra_range(self) -> tuple[int, int] | None:
        """(start, stop) of the spectra columns, stop exclusive; None without spectra."""
        return self._spectra_range

    @property
    def collapsed_column(self) -> int | None:
        """Logical index of the collapsed spectra column, None without spectra."""
        return self._df.shape[1] if self._spectra_range else None

    def collapsed_text(self, row: int) -> str:
        """Spectrum of a row as text: all values separated by commas."""
        text = self._collapsed_cache.get(row)
        if text is None:
            if self._spectra_matrix is None:
                start, stop = self._spectra_range
                self._spectra_matrix = self._df.iloc[:, start:stop].to_numpy(dtype=float)
            values = self._spectra_matrix[row]
            # Rounded to float32 precision (about 7 significant digits), written as the
            # shortest text of that float32 value. The lost digits are only noise.
            parts = ["" if v != v else str(v) for v in values.astype(np.float32)]
            text = COLLAPSED_SEPARATOR.join(parts)
            self._collapsed_cache[row] = text
        return text

    def collapsed_texts(self) -> list[str]:
        """Collapsed spectra of all rows (e.g. for saving)."""
        if not self._spectra_range:
            return []
        return [self.collapsed_text(r) for r in range(self.rowCount())]

    def column_type(self, column: int) -> ColumnType | None:
        if column == self.collapsed_column:
            return ColumnType.SPECTRA
        return self._types[column]

    def set_column_type(self, column: int, column_type: ColumnType) -> None:
        """Change the group of a column and repaint it."""
        self._types[column] = column_type
        self._brushes[column] = QBrush(QColor(column_type.color))
        self._display.pop(column, None)  # the new group may have another format
        self._update_ignored_rows()  # the column may have joined or left the Ignored group
        if self.rowCount():
            self.dataChanged.emit(
                self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1),
                [Qt.DisplayRole, Qt.BackgroundRole, Qt.ForegroundRole, Qt.FontRole],
            )
        self.headerDataChanged.emit(Qt.Horizontal, column, column)

    def rename_column(self, column: int, name: str) -> None:
        names = list(self._df.columns)
        names[column] = name
        self._df.columns = names
        self.headerDataChanged.emit(Qt.Horizontal, column, column)

    def column_values(self, column: int):
        """The values of a column (numpy array), e.g. to sort the rows by it."""
        return self._columns[column]

    def remove_columns(self, columns: list[int]) -> None:
        """Delete columns (by position) from the DataFrame and the view."""
        drop = set(columns)
        keep = [i for i in range(self._df.shape[1]) if i not in drop]
        self.beginResetModel()
        self._df = self._df.iloc[:, keep].copy()
        self._columns = [self._columns[i] for i in keep]
        self._bool = [self._bool[i] for i in keep]
        self._brushes = [self._brushes[i] for i in keep]
        self._types[:] = [self._types[i] for i in keep]  # in place: the list is shared
        self._display.clear()
        self._update_spectra_range()
        self._update_ignored_rows()
        self.endResetModel()

    @property
    def dataframe(self) -> pd.DataFrame:
        return self._df

    @property
    def column_types(self) -> list[ColumnType]:
        return self._types

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else self._df.shape[0]

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else self._df.shape[1] + (1 if self._spectra_range else 0)

    def is_bool_column(self, column: int) -> bool:
        return self._bool[column]

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        flags = super().flags(index)
        if index.isValid() and index.column() < len(self._bool) and self._bool[index.column()]:
            flags |= Qt.ItemIsUserCheckable
        return flags

    def setData(self, index: QModelIndex, value, role: int = Qt.EditRole) -> bool:
        if (not index.isValid() or role != Qt.CheckStateRole or index.column() >= len(self._bool)
                or not self._bool[index.column()]):
            return False
        row, col = index.row(), index.column()
        checked = Qt.CheckState(value) == Qt.Checked
        self._df.iat[row, col] = checked
        self._columns[col] = self._df.iloc[:, col].to_numpy()
        self.dataChanged.emit(index, index, [Qt.CheckStateRole])
        if self._types[col] == ColumnType.IGNORED:
            self._update_ignored_rows()
            self.dataChanged.emit(self.index(row, 0), self.index(row, self.columnCount() - 1),
                                  [Qt.FontRole])
        self.value_changed.emit(row, col)
        return True

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.FontRole:
            return self._strike_font if self._ignored_rows[index.row()] else None
        if index.column() == self.collapsed_column:
            return self._collapsed_data(index.row(), role)
        value = self._columns[index.column()][index.row()]

        if self._bool[index.column()]:
            if role == Qt.CheckStateRole:
                return Qt.Checked if value else Qt.Unchecked
            if role in (Qt.DisplayRole, Qt.ToolTipRole):
                return None if role == Qt.DisplayRole else ("True" if value else "False")
        if role == Qt.DisplayRole:
            text = self.display_text(index.row(), index.column())
            return self._format(value) if text is None else text
        if role == Qt.TextAlignmentRole:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return int(Qt.AlignRight | Qt.AlignVCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.ToolTipRole:
            return self._format(value)
        if role == Qt.BackgroundRole:
            return self._brushes[index.column()]
        if role == Qt.ForegroundRole and self._brushes[index.column()] is not None:
            return self._text_brush
        return None

    def _collapsed_data(self, row: int, role: int):
        if role == Qt.DisplayRole:
            return self.collapsed_text(row)
        if role == Qt.ToolTipRole:
            parts = self.collapsed_text(row).split(COLLAPSED_SEPARATOR)
            more = f"{COLLAPSED_SEPARATOR}... ({len(parts)} values)" if len(parts) > 12 else ""
            return COLLAPSED_SEPARATOR.join(parts[:12]) + more
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.BackgroundRole:
            return self._spectra_brush
        if role == Qt.ForegroundRole:
            return self._text_brush
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole):
        if orientation == Qt.Horizontal and section == self.collapsed_column:
            if role == Qt.DisplayRole:
                return COLLAPSED_HEADER
            if role == Qt.ToolTipRole:
                start, stop = self._spectra_range
                return (f"{COLLAPSED_HEADER} (collapsed)\n{stop - start} values per row, "
                        f"separated by '{COLLAPSED_SEPARATOR}'\nType: {ColumnType.SPECTRA.label}")
            if role == Qt.BackgroundRole:
                return self._spectra_brush
            if role == Qt.ForegroundRole:
                return self._text_brush
            return None
        if orientation == Qt.Horizontal:
            if role == Qt.DisplayRole:
                if self._types[section] == ColumnType.IGNORED:
                    return IGNORED_HEADER
                return str(self._df.columns[section])
            if role == Qt.ToolTipRole:
                col_type = self._types[section]
                name = str(self._df.columns[section])
                return f"{name}\nType: {col_type.label}" if col_type else name
            if role == Qt.BackgroundRole:
                return self._brushes[section]
            if role == Qt.ForegroundRole and self._brushes[section] is not None:
                return self._text_brush
            return None
        if role == Qt.DisplayRole:
            return str(section + 1)  # running number, starting with 1
        return None

    @staticmethod
    def _format(value) -> str:
        if value is None:
            return ""
        if isinstance(value, float):
            if math.isnan(value):
                return ""
            return f"{value:.6g}"
        if value is pd.NaT or (not isinstance(value, str) and pd.isna(value)):
            return ""
        return str(value)
