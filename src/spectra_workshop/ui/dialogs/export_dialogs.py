"""Option dialogs for the export functions."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QLabel,
    QRadioButton,
    QVBoxLayout,
)

from spectra_workshop.fileio.excel_io import EXCEL_MAX_COLUMNS, LAYOUT_COLLAPSED, LAYOUT_EXPANDED


class ExcelExportDialog(QDialog):
    """Asks how the spectra are stored in the Excel file (default: collapsed)."""

    def __init__(self, n_points: int, n_columns: int, parent=None, title: str = "Export Excel",
                 layout: str = LAYOUT_COLLAPSED, project: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)

        box = QGroupBox("Spectra")
        self.collapsed = QRadioButton("Collapsed: one text cell per spectrum")
        self.expanded = QRadioButton("Expanded: one column per data point")
        group = QButtonGroup(self)
        group.addButton(self.collapsed)
        group.addButton(self.expanded)
        (self.expanded if layout == LAYOUT_EXPANDED else self.collapsed).setChecked(True)

        collapsed_note = QLabel(f"{n_points} values per row, separated by commas.\n"
                                "Values are rounded to about 7 significant digits (float32).")
        expanded_note = QLabel("Full precision; the values can be used directly in Excel.")
        for note in (collapsed_note, expanded_note):
            note.setStyleSheet("color: gray; margin-left: 22px;")
        if n_columns > EXCEL_MAX_COLUMNS:
            if project:
                expanded_note.setText(f"Tables with more than {EXCEL_MAX_COLUMNS} columns "
                                      "are saved collapsed (Excel limit).")
            else:
                self.expanded.setEnabled(False)
                self.collapsed.setChecked(True)
                expanded_note.setText(f"Not possible: {n_columns} columns, "
                                      f"Excel allows at most {EXCEL_MAX_COLUMNS}.")

        box_layout = QVBoxLayout(box)
        box_layout.addWidget(self.collapsed)
        box_layout.addWidget(collapsed_note)
        box_layout.addWidget(self.expanded)
        box_layout.addWidget(expanded_note)

        hint = QLabel("File information (as JSON in the comment of cell A1), column groups "
                      "(header colors), ignored samples (struck through) and hidden columns "
                      "are saved too, so the file can be opened again without losses.")
        hint.setWordWrap(True)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(box)
        layout.addWidget(hint)
        layout.addWidget(buttons)

    @property
    def layout_choice(self) -> str:
        return LAYOUT_EXPANDED if self.expanded.isChecked() else LAYOUT_COLLAPSED
