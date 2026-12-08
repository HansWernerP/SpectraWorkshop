"""Undo/redo commands of a data window (Edit > Undo = Ctrl+Z, Edit > Redo = Ctrl+Y).

Every change of a table goes through the QUndoStack of its DataWindow. Small changes
store only the old and new values; changes of the table structure (rows or columns
deleted or inserted) store a copy of the table before the change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable

import numpy as np
from PySide6.QtGui import QUndoCommand

if TYPE_CHECKING:
    from spectra_workshop.core.column_types import ColumnType
    from spectra_workshop.ui.data_window import DataWindow

UNDO_LIMIT = 50  # steps per table


class _WindowCommand(QUndoCommand):
    """Base: the first redo() is the original action; later ones are a real redo."""

    def __init__(self, window: DataWindow, text: str) -> None:
        super().__init__(text)
        self.window = window
        self._first = True

    def redo(self) -> None:
        self._apply(redo=True)
        if not self._first:
            self.window.data_reset.emit()  # Properties etc. show the restored state
        self._first = False

    def undo(self) -> None:
        self._apply(redo=False)
        self.window.data_reset.emit()

    def _apply(self, redo: bool) -> None:
        raise NotImplementedError


class SetFlagsCommand(_WindowCommand):
    """New values of a boolean column, e.g. the Ignored flags."""

    def __init__(self, window, text: str, column: int, old, new, already_done: bool = False) -> None:
        super().__init__(window, text)
        self.column = column
        self.old = np.asarray(old, dtype=bool).copy()
        self.new = np.asarray(new, dtype=bool).copy()
        self._skip = already_done  # e.g. a checkbox the user clicked: the value is already set

    def _apply(self, redo: bool) -> None:
        if self._skip:
            self._skip = False
            return
        self.window._set_flags(self.column, self.new if redo else self.old)


class SetColumnTypeCommand(_WindowCommand):
    def __init__(self, window, column: int, old: ColumnType, new: ColumnType) -> None:
        super().__init__(window, f"Change Group of '{window.df.columns[column]}' to {new.label}")
        self.column, self.old, self.new = column, old, new

    def _apply(self, redo: bool) -> None:
        self.window._apply_column_type(self.column, self.new if redo else self.old)


class RenameColumnCommand(_WindowCommand):
    def __init__(self, window, column: int, old: str, new: str) -> None:
        super().__init__(window, f"Rename Column '{old}' to '{new}'")
        self.column, self.old, self.new = column, old, new

    def _apply(self, redo: bool) -> None:
        self.window._rename_column(self.column, self.new if redo else self.old)


class SetHiddenCommand(_WindowCommand):
    def __init__(self, window, text: str, old: list[bool], new: list[bool]) -> None:
        super().__init__(window, text)
        self.old, self.new = list(old), list(new)

    def _apply(self, redo: bool) -> None:
        self.window._apply_hidden(self.new if redo else self.old)


class StructureCommand(_WindowCommand):
    """Rows or columns deleted/inserted: undo restores a copy of the whole table."""

    def __init__(self, window, text: str, action: Callable[[], None]) -> None:
        super().__init__(window, text)
        self.action = action
        self.before = None

    def _apply(self, redo: bool) -> None:
        if redo:
            self.before = self.window._snapshot()
            self.action()
        else:
            self.window._restore(self.before)
            self.before = None  # taken again on redo
