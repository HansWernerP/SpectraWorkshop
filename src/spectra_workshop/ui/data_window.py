"""MDI child window that shows a pandas DataFrame in a table."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QRect, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QBrush, QPalette, QUndoStack
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleFactory,
    QStyleOptionButton,
    QStyleOptionViewItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from spectra_workshop.core.column_types import (
    COLUMN_GROUPS_ATTR,
    FILE_HEADER_ATTR,
    HIDDEN_COLUMNS_ATTR,
    IGNORED_COLUMNS_ATTR,
    SOURCE_ATTR,
    SPECTRA_VIEW_ATTR,
    TITLE_ATTR,
    WINISI_RAW_ATTR,
    ColumnType,
    classify_columns,
)
from spectra_workshop.ui.dataframe_model import DataFrameModel
from spectra_workshop.core.preferences import load_preferences, matches_hidden, order_columns
from spectra_workshop.ui.undo_commands import (
    UNDO_LIMIT,
    RenameColumnCommand,
    SetColumnTypeCommand,
    SetFlagsCommand,
    SetHiddenCommand,
    StructureCommand,
)

COLLAPSED_COLUMN_WIDTH = 160
IGNORED_COLUMN_WIDTH = 42
# Selected cells keep the color of their column group but get much darker.
SELECTION_DARKER = 150  # QColor.darker() factor: 150 = 1/1.5 of the brightness

# How the spectra are shown in the table.
SPECTRA_EXPANDED = "expanded"    # one column per data point
SPECTRA_COLLAPSED = "collapsed"  # one text column per row, values separated by commas
SPECTRA_HIDDEN = "hidden"        # no spectra columns shown
SPECTRA_VIEWS = (SPECTRA_EXPANDED, SPECTRA_COLLAPSED, SPECTRA_HIDDEN)


def format_number(value: float) -> str:
    """950.0 -> '950', 14304.00 -> '14304', 2.5 -> '2.5'."""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


@dataclass
class SpectralAxis:
    first: float
    last: float
    step: float
    points: int
    uniform: bool

    def range_text(self) -> str:
        text = f"{format_number(self.first)}-{format_number(self.last)}"
        if self.points > 1:
            step = format_number(round(self.step, 6))
            text += f", {step}" if self.uniform else f", ~{step} (variable)"
        return text


class CheckBoxDelegate(QStyledItemDelegate):
    """Draws the checkbox of boolean columns centered in the cell; a click toggles it.

    Also draws selected cells with a clearly darker background (the native selection
    color of Windows is very light and hard to see on the colored column groups).
    """

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        if not option.state & QStyle.State_Selected:
            return
        brush = option.backgroundBrush
        base = brush.color() if brush.style() != Qt.NoBrush else option.palette.color(QPalette.Base)
        option.backgroundBrush = QBrush(base.darker(SELECTION_DARKER))
        # Draw the darkened background instead of the style's own selection highlight.
        option.state &= ~QStyle.State_Selected

    def _check_rect(self, option) -> QRect:
        style = option.widget.style() if option.widget else QApplication.style()
        size = style.subElementRect(QStyle.SE_CheckBoxIndicator, QStyleOptionButton(), option.widget).size()
        rect = QRect(0, 0, size.width(), size.height())
        rect.moveCenter(option.rect.center())
        return rect

    def paint(self, painter, option, index) -> None:
        state = index.data(Qt.CheckStateRole)
        if state is None:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.features &= ~QStyleOptionViewItem.HasCheckIndicator
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)  # background, selection
        box = QStyleOptionButton()
        box.rect = self._check_rect(option)
        box.state = QStyle.State_Enabled | (QStyle.State_On if state == Qt.Checked else QStyle.State_Off)
        style.drawPrimitive(QStyle.PE_IndicatorCheckBox, box, painter, opt.widget)

    def editorEvent(self, event, model, option, index) -> bool:
        state = index.data(Qt.CheckStateRole)
        if state is None or not (index.flags() & Qt.ItemIsUserCheckable):
            return super().editorEvent(event, model, option, index)
        if event.type() == QEvent.MouseButtonRelease:
            if event.button() != Qt.LeftButton or not option.rect.contains(event.position().toPoint()):
                return False
        elif event.type() == QEvent.MouseButtonDblClick:
            return True  # the release of the first click already toggled it
        elif not (event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Space, Qt.Key_Select)):
            return False
        new = Qt.Unchecked if state == Qt.Checked else Qt.Checked
        return model.setData(index, new, Qt.CheckStateRole)


def sort_ranks(values, descending: bool) -> list[int]:
    """Position of every row when the rows are sorted by these values. Empty values come
    last in both directions; equal values keep their order. Text that is all numbers is
    sorted as numbers, other text without regard to case."""
    s = pd.Series(values)
    t = pd.api.types
    if not (t.is_numeric_dtype(s) or t.is_bool_dtype(s) or t.is_datetime64_any_dtype(s)):
        s = s.astype(object)
        missing = s.isna() | s.map(lambda v: isinstance(v, str) and not v.strip())
        numbers = pd.to_numeric(s.where(~missing), errors="coerce")
        if numbers.notna().sum() == (~missing).sum():
            s = numbers
        else:
            s = s.map(lambda v: str(v).lower()).where(~missing)
    order = s.sort_values(ascending=not descending, na_position="last", kind="stable").index.to_numpy()
    ranks = np.empty(len(order), dtype=np.int64)
    ranks[order] = np.arange(len(order))
    return ranks.tolist()


class SortProxyModel(QSortFilterProxyModel):
    """Shows the rows of the table in a sorted order; the table itself is not changed.

    The order comes from set_ranks() (position of every source row); None = table order."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setDynamicSortFilter(False)  # an edited value (e.g. a checkbox) does not move its row
        self._ranks: list[int] | None = None

    def set_ranks(self, ranks: list[int] | None) -> None:
        self._ranks = ranks
        self.sort(-1)  # back to the table order
        if ranks is not None:
            self.sort(0, Qt.AscendingOrder)

    def lessThan(self, left, right) -> bool:
        ranks = self._ranks
        if ranks is None or len(ranks) != self.sourceModel().rowCount():
            return left.row() < right.row()
        return ranks[left.row()] < ranks[right.row()]


class DataWindow(QWidget):
    """Widget placed inside a QMdiSubWindow. Holds one DataFrame."""

    column_types_changed = Signal()
    columns_deleted = Signal()
    columns_visibility_changed = Signal()
    values_changed = Signal()  # a cell value was edited (e.g. a checkbox toggled)
    spectra_view_changed = Signal(str)
    sort_changed = Signal()  # the rows are shown in another order (the table is unchanged)
    # Rows deleted or a state restored by undo/redo: everything shown about the table may differ.
    data_reset = Signal()

    def __init__(self, df: pd.DataFrame, source_path: Path, title: str | None = None, parent=None) -> None:
        super().__init__(parent)
        # Everything the importer passed along (header info, raw WinISI bytes, ...).
        self.source_attrs: dict = dict(df.attrs)
        # Header information of the source file (e.g. WinISI), editable in Properties.
        self.file_header: dict[str, object] = dict(df.attrs.get(FILE_HEADER_ATTR, {}))
        legacy = self.file_header.pop("As Received Basis", None)  # Excel files of an earlier version
        if legacy is not None and "Moisture Basis" not in self.file_header:
            self.file_header["Moisture Basis"] = "As Received" if str(legacy).upper() == "YES" else "Dry Matter"
        # Classification may add a "Sample ID" column, so keep the returned frame.
        df, column_types = classify_columns(df)
        # A table state saved by this program (Excel project, derived data set) is kept;
        # newly imported data gets the column order, hidden columns and view of Preferences.
        restored = SPECTRA_VIEW_ATTR in self.source_attrs or bool(self.source_attrs.get(COLUMN_GROUPS_ATTR))
        all_prefs = load_preferences()
        prefs = None if restored else all_prefs
        if prefs is not None:
            df, column_types = order_columns(df, column_types, prefs.group_order)
        self.source = dict(self.source_attrs.get(SOURCE_ATTR) or {})
        if self.source.get("folder") and self.source.get("file"):
            # Restored from Excel: show where the data originally came from.
            source_path = Path(self.source["folder"]) / self.source["file"]
        self.source_path = source_path
        self.source.setdefault("file", source_path.name)
        self.source.setdefault("format", source_path.suffix.lstrip(".").upper() or "Unknown")

        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(UNDO_LIMIT)
        self.model = DataFrameModel(df, column_types, self)
        self.model.value_changed.connect(self._on_value_changed)
        self.model.set_formats(all_prefs.column_formats())  # display only, for every table
        self._hidden = [False] * df.shape[1]  # per column: hidden in the table view
        self._spectra_view = SPECTRA_EXPANDED
        # Click on a column header: sort the display ascending, descending, back to the table order.
        self.proxy = SortProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self._sort_column: int | None = None
        self._sort_descending = False
        self.model.modelReset.connect(lambda: self.set_sort(None))
        self.table = QTableView(self)
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table.setItemDelegate(CheckBoxDelegate(self.table))
        header = self.table.horizontalHeader()
        header.setDefaultSectionSize(90)
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self._on_header_clicked)
        # The native Windows/macOS header styles ignore background colors; Fusion shows them.
        self._header_style = QStyleFactory.create("Fusion")
        if self._header_style is not None:
            self._header_style.setParent(self)
            header.setStyle(self._header_style)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self._apply_column_widths()
        self._apply_column_visibility()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.table)

        # Restore the table state saved with the data (e.g. in an Excel file of this program).
        if prefs is None:
            hidden = set(self.source_attrs.get(HIDDEN_COLUMNS_ATTR, []))
            hide = [i for i, n in enumerate(df.columns) if n in hidden]
            view = self.source_attrs.get(SPECTRA_VIEW_ATTR)
        else:
            hide = [i for i, (n, t) in enumerate(zip(df.columns, column_types))
                    if t not in (ColumnType.SAMPLE_ID, ColumnType.SPECTRA)
                    and matches_hidden(n, prefs.hidden_columns)]
            view = prefs.spectra_view
        if hide:
            self.set_columns_hidden(hide, True)
        if view in SPECTRA_VIEWS and self.has_spectra():
            self.set_spectra_view(view)

        self.setWindowTitle(title or self.source_attrs.get(TITLE_ATTR) or source_path.name)
        self.undo_stack.clear()  # restoring the saved state is not a step to undo
        self.data_reset.connect(self._on_data_reset)

    @property
    def df(self) -> pd.DataFrame:
        return self.model.dataframe

    @property
    def column_types(self) -> list[ColumnType]:
        return self.model.column_types

    def delete_columns(self, columns: list[int]) -> None:
        columns = sorted(set(columns))
        text = (f"Delete Column '{self.df.columns[columns[0]]}'" if len(columns) == 1
                else f"Delete {len(columns)} Columns")
        self.undo_stack.push(StructureCommand(self, text, lambda: self._delete_columns(columns)))

    def _delete_columns(self, columns: list[int]) -> None:
        drop = set(columns)
        self._hidden = [h for i, h in enumerate(self._hidden) if i not in drop]
        self.model.remove_columns(columns)
        self._after_model_reset()
        self.columns_deleted.emit()
        self.column_types_changed.emit()

    def _after_model_reset(self) -> None:
        """The model reset loses the header's hidden sections and widths: apply them again."""
        if not self.has_spectra():
            self._spectra_view = SPECTRA_EXPANDED
        # The header keeps its moved sections across a model reset. The collapsed spectra
        # column was moved there; with columns added or removed another column would now
        # sit at that place. Back to the table order; _apply_column_visibility moves it again.
        header = self.table.horizontalHeader()
        if header.sectionsMoved():
            for logical in range(header.count()):
                visual = header.visualIndex(logical)
                if visual != logical:
                    header.moveSection(visual, logical)
        self._apply_column_widths()
        self._apply_column_visibility()
        if self._spectra_view == SPECTRA_COLLAPSED and self.model.collapsed_column is not None:
            self.table.horizontalHeader().resizeSection(self.model.collapsed_column, COLLAPSED_COLUMN_WIDTH)

    def is_column_hidden(self, column: int) -> bool:
        return self._hidden[column]

    def hidden_count(self) -> int:
        return sum(self._hidden)

    def set_columns_hidden(self, columns: list[int], hidden: bool) -> None:
        """Hide or show columns in the table. The data stays in the DataFrame."""
        new = list(self._hidden)
        for col in columns:
            new[col] = hidden
        if new == self._hidden:
            return
        verb = "Hide" if hidden else "Show"
        text = f"{verb} Column" if len(columns) == 1 else f"{verb} {len(columns)} Columns"
        self.undo_stack.push(SetHiddenCommand(self, text, self._hidden, new))

    def _apply_hidden(self, hidden: list[bool]) -> None:
        self._hidden = list(hidden)
        self._apply_column_visibility()
        self.columns_visibility_changed.emit()

    # ------------------------------------------------------- spectra display
    def has_spectra(self) -> bool:
        return self.model.spectra_range is not None

    @property
    def spectra_view(self) -> str:
        """SPECTRA_EXPANDED, SPECTRA_COLLAPSED or SPECTRA_HIDDEN."""
        return self._spectra_view

    def set_spectra_view(self, view: str) -> None:
        if view not in SPECTRA_VIEWS:
            raise ValueError(f"Unknown spectra view: {view}")
        if view == self._spectra_view:
            return
        self._spectra_view = view
        self._apply_column_visibility()
        extra = self.model.collapsed_column
        if view == SPECTRA_COLLAPSED and extra is not None:
            # Narrow column: the text is only an overview, the tooltip shows the first values.
            self.table.horizontalHeader().resizeSection(extra, COLLAPSED_COLUMN_WIDTH)
        self.spectra_view_changed.emit(view)

    def _apply_column_widths(self) -> None:
        """Narrow columns for the checkboxes of the Ignored group."""
        header = self.table.horizontalHeader()
        for col, col_type in enumerate(self.column_types):
            if col_type == ColumnType.IGNORED:
                header.resizeSection(col, IGNORED_COLUMN_WIDTH)

    def _apply_column_visibility(self) -> None:
        """Show/hide the columns: user-hidden columns and the spectra view."""
        spectra = self.model.spectra_range
        hide_spectra = spectra is not None and self._spectra_view != SPECTRA_EXPANDED
        for col, hidden in enumerate(self._hidden):
            is_spectrum = spectra is not None and spectra[0] <= col < spectra[1]
            self.table.setColumnHidden(col, hidden or (hide_spectra and is_spectrum))
        extra = self.model.collapsed_column
        if extra is None:
            return
        header = self.table.horizontalHeader()
        # The collapsed column is the last one in the model; show it where the spectra are.
        target = header.visualIndex(spectra[0])
        if header.visualIndex(extra) != target - 1:
            header.moveSection(header.visualIndex(extra), target)
        self.table.setColumnHidden(extra, self._spectra_view != SPECTRA_COLLAPSED)

    def ignored_count(self) -> int | None:
        """Rows marked in the "Ignored" group column (None if there is no such column)."""
        for col, col_type in enumerate(self.column_types):
            if col_type == ColumnType.IGNORED and pd.api.types.is_bool_dtype(self.df.dtypes.iloc[col]):
                return int(self.df.iloc[:, col].sum())
        return None

    def set_header_value(self, name: str, value: object) -> None:
        self.file_header[name] = value

    def summary(self) -> str:
        rows, cols = self.df.shape
        return f"{rows} rows × {cols} columns"

    def type_counts(self) -> list[tuple[ColumnType, int]]:
        counts = Counter(self.column_types)
        return [(t, counts[t]) for t in ColumnType if counts[t]]

    def set_column_type(self, column: int, column_type: ColumnType) -> None:
        old = self.column_types[column]
        if old == column_type:
            return
        self.undo_stack.push(SetColumnTypeCommand(self, column, old, column_type))

    def rename_column(self, column: int, name: str) -> None:
        old = str(self.df.columns[column])
        if name != old:
            self.undo_stack.push(RenameColumnCommand(self, column, old, name))

    def _rename_column(self, column: int, name: str) -> None:
        self.model.rename_column(column, name)
        self.column_types_changed.emit()
        self.values_changed.emit()  # e.g. the spectra windows show the column names

    def _apply_column_type(self, column: int, column_type: ColumnType) -> None:
        self.model.set_column_type(column, column_type)  # shares the list with self.column_types
        self.column_types_changed.emit()
        self.values_changed.emit()  # the number of ignored samples may differ

    # ---------------------------------------------------------- undo / redo
    def _on_value_changed(self, row: int, column: int) -> None:
        """A checkbox was clicked in the table: record it for undo."""
        self.values_changed.emit()
        if not self.model.is_bool_column(column):
            return
        new = self.df.iloc[:, column].to_numpy(dtype=bool)
        old = new.copy()
        old[row] = not old[row]
        name = self.df.columns[column]
        self.undo_stack.push(SetFlagsCommand(self, f"Toggle '{name}' of Row {row + 1}",
                                             column, old, new, already_done=True))

    def _set_flags(self, column: int, values) -> None:
        self.model.set_bool_column(column, values)
        self.values_changed.emit()

    def _snapshot(self) -> dict:
        """Copy of everything a structure change may alter (for undo)."""
        return {
            "df": self.df.copy(),
            "types": list(self.column_types),
            "hidden": list(self._hidden),
            "raw": self.source_attrs.get(WINISI_RAW_ATTR),
            "view": self._spectra_view,
        }

    def _restore(self, state: dict) -> None:
        self.model.set_frame(state["df"], state["types"])
        self._hidden = list(state["hidden"])
        self._set_raw(state["raw"])
        self._spectra_view = state["view"]
        self._after_model_reset()

    def _set_raw(self, raw) -> None:
        if raw is None:
            self.source_attrs.pop(WINISI_RAW_ATTR, None)
        else:
            self.source_attrs[WINISI_RAW_ATTR] = raw

    def _on_data_reset(self) -> None:
        self.table.clearSelection()

    # ------------------------------------------------------ ignored samples
    def ignored_column(self) -> int | None:
        """The boolean column of the Ignored group (None if the table has none)."""
        for col, col_type in enumerate(self.column_types):
            if col_type == ColumnType.IGNORED and self.model.is_bool_column(col):
                return col
        return None

    def ignored_rows(self) -> list[int]:
        return [r for r in range(self.model.rowCount()) if self.model.is_row_ignored(r)]

    def ignore_rows(self, rows: list[int]) -> int:
        """Mark samples as ignored (kept, but not used). Returns the number of newly ignored samples."""
        col = self.ignored_column()
        current = (self.df.iloc[:, col].to_numpy(dtype=bool) if col is not None
                   else np.zeros(self.model.rowCount(), dtype=bool))
        new = current.copy()
        new[list(rows)] = True
        count = int((new & ~current).sum())
        if count == 0:
            return 0
        text = f"Ignore {count} Sample" + ("s" if count != 1 else "")
        if col is not None:
            self.undo_stack.push(SetFlagsCommand(self, text, col, current, new))
        else:
            # No Ignored column yet (e.g. CSV, JCAMP-DX): insert one after the Sample ID.
            self.undo_stack.push(StructureCommand(self, text, lambda: self._insert_ignored_column(new)))
        return count

    def _insert_ignored_column(self, values) -> None:
        df = self.df.copy()
        name = "Ignored"
        while name in df.columns:
            name += "_"
        position = min(1, df.shape[1])
        df.insert(position, name, pd.Series(np.asarray(values, dtype=bool), index=df.index))
        types = list(self.column_types)
        types.insert(position, ColumnType.IGNORED)
        self._hidden.insert(position, False)
        self.model.set_frame(df, types)
        self._after_model_reset()
        self.source_attrs[IGNORED_COLUMNS_ATTR] = [name]
        self.data_reset.emit()

    def restore_rows(self, rows: list[int] | None = None) -> int:
        """Use ignored samples again (all of them if rows is None). Returns their number."""
        col = self.ignored_column()
        if col is None:
            return 0
        current = self.df.iloc[:, col].to_numpy(dtype=bool)
        new = current.copy()
        if rows is None:
            new[:] = False
        else:
            new[list(rows)] = False
        count = int((current & ~new).sum())
        if count:
            text = f"Restore {count} Ignored Sample" + ("s" if count != 1 else "")
            self.undo_stack.push(SetFlagsCommand(self, text, col, current, new))
        return count

    def replace_table(self, df: pd.DataFrame, types: list[ColumnType], hidden: list[bool], raw, text: str) -> None:
        """Replace the whole table (e.g. after Merge) as one step that can be undone."""
        self.undo_stack.push(StructureCommand(self, text, lambda: self._replace_table(df, types, hidden, raw)))

    def _replace_table(self, df: pd.DataFrame, types: list[ColumnType], hidden: list[bool], raw) -> None:
        self.model.set_frame(df.copy(), types)  # a copy: later edits must not change the redo data
        self._hidden = list(hidden)
        self._set_raw(raw)
        self._after_model_reset()
        ignored = [str(c) for c, t in zip(df.columns, types) if t == ColumnType.IGNORED]
        if ignored:
            self.source_attrs[IGNORED_COLUMNS_ATTR] = ignored
        self.values_changed.emit()
        self.data_reset.emit()

    def delete_rows(self, rows: list[int], text: str) -> int:
        """Delete (purge) samples from the table. Returns their number."""
        rows = sorted(set(rows))
        if rows:
            self.undo_stack.push(StructureCommand(self, text, lambda: self._delete_rows(rows)))
        return len(rows)

    def _delete_rows(self, rows: list[int]) -> None:
        drop = set(rows)
        self._keep_rows([r for r in range(self.model.rowCount()) if r not in drop])

    def _keep_rows(self, keep: list[int]) -> None:
        """New table of these rows in this order (rows deleted or sorted)."""
        self.model.set_frame(self.df.iloc[keep].reset_index(drop=True), self.column_types)
        self._set_raw(self.raw_for_rows(keep))
        self._after_model_reset()
        self.values_changed.emit()
        self.data_reset.emit()

    def raw_for_rows(self, keep: list[int]):
        """The original WinISI bytes reduced to some rows (None if they do not fit the rows)."""
        raw = self.source_attrs.get(WINISI_RAW_ATTR)
        if not raw:
            return None
        samples = raw.get("samples", [])
        n_rows = len(samples)
        new = dict(raw)
        new["samples"] = [samples[r] for r in keep if r < n_rows]
        tail = raw.get("tail", "")
        if n_rows and len(tail) == 32 * n_rows:  # 16 bytes (32 hex digits) per sample
            new["tail"] = "".join(tail[32 * r:32 * r + 32] for r in keep)
        return new

    # ------------------------------------------------------ sample selection
    def selected_rows(self) -> list[int]:
        """Rows (samples) selected as a whole, e.g. by a click on the row header."""
        return sorted(self.proxy.mapToSource(index).row()
                      for index in self.table.selectionModel().selectedRows())

    def select_rows(self, rows: list[int], add: bool = False) -> None:
        """Select whole rows; replaces the current selection unless add is True."""
        last_col = self.model.columnCount() - 1
        selection = QItemSelection()
        start = prev = None
        for row in sorted(set(rows)) + [None]:  # None closes the last range
            if row is not None and prev is not None and row == prev + 1:
                prev = row
                continue
            if start is not None:
                selection.select(self.model.index(start, 0), self.model.index(prev, last_col))
            start = prev = row
        flags = QItemSelectionModel.Select if add else QItemSelectionModel.ClearAndSelect
        self.table.selectionModel().select(self.proxy.mapSelectionFromSource(selection), flags)
        if rows:
            # The first of the rows as shown (the display may be sorted).
            first = min(self.proxy.mapFromSource(self.model.index(r, 0)).row() for r in set(rows))
            self.table.scrollTo(self.proxy.index(first, max(self.table.columnAt(0), 0)))

    def reverse_row_selection(self) -> None:
        selected = set(self.selected_rows())
        self.select_rows([r for r in range(self.model.rowCount()) if r not in selected])

    def clear_row_selection(self) -> None:
        self.table.selectionModel().clearSelection()

    def show_column(self, column: int) -> None:
        """Scroll the table to a column and select it."""
        if self._hidden[column] or self.table.isColumnHidden(column):
            return
        self.table.scrollTo(self.proxy.index(0, column), QAbstractItemView.PositionAtCenter)
        self.table.selectColumn(column)

    # ------------------------------------------------------- display order
    @property
    def sort_column(self) -> int | None:
        """Column the display is sorted by (None = table order)."""
        return self._sort_column

    @property
    def sort_descending(self) -> bool:
        return self._sort_descending

    def _on_header_clicked(self, column: int) -> None:
        """1st click: ascending, 2nd: descending, 3rd: table order again."""
        if column == self.model.collapsed_column:
            self.set_sort(self._sort_column, self._sort_descending)  # keep (the header flips the arrow)
        elif column != self._sort_column:
            self.set_sort(column, False)
        elif not self._sort_descending:
            self.set_sort(column, True)
        else:
            self.set_sort(None)

    def set_sort(self, column: int | None, descending: bool = False) -> None:
        """Show the rows sorted by a column (None: in the order of the table)."""
        if column is not None and not 0 <= column < self.df.shape[1]:
            column = None
        header = self.table.horizontalHeader() if hasattr(self, "table") else None
        changed = (column, descending) != (self._sort_column, self._sort_descending)
        self._sort_column = column
        self._sort_descending = bool(descending) and column is not None
        if column is None:
            self.proxy.set_ranks(None)
        else:
            self.proxy.set_ranks(sort_ranks(self.model.column_values(column), self._sort_descending))
        if header is not None:
            header.setSortIndicatorShown(column is not None)
            if column is not None:
                header.setSortIndicator(column, Qt.DescendingOrder if self._sort_descending
                                        else Qt.AscendingOrder)
        if changed:
            self.sort_changed.emit()

    def display_order(self) -> list[int]:
        """Table rows in the order they are shown."""
        return [self.proxy.mapToSource(self.proxy.index(r, 0)).row() for r in range(self.proxy.rowCount())]

    def apply_display_order(self) -> bool:
        """Sort the table itself in the order shown (one step that can be undone)."""
        order = self.display_order()
        if self._sort_column is None or order == sorted(order):
            return False
        name = self.df.columns[self._sort_column]
        direction = "Descending" if self._sort_descending else "Ascending"
        self.undo_stack.push(StructureCommand(self, f"Sort Rows by '{name}' ({direction})",
                                              lambda: self._keep_rows(order)))
        return True

    def spectral_axis(self) -> SpectralAxis | None:
        xs = [float(str(self.df.columns[i]).strip())
              for i, t in enumerate(self.column_types) if t == ColumnType.SPECTRA]
        if not xs:
            return None
        step = (xs[-1] - xs[0]) / (len(xs) - 1) if len(xs) > 1 else 0.0
        diffs = [b - a for a, b in zip(xs, xs[1:])]
        uniform = all(abs(d - step) <= abs(step) * 0.01 + 1e-9 for d in diffs)
        return SpectralAxis(xs[0], xs[-1], step, len(xs), uniform)
