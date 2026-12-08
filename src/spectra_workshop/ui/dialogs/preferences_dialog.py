"""Edit > Preferences: settings in groups (Data Set, Graphic, Calibration, Validation)."""

from __future__ import annotations

import pandas as pd
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from spectra_workshop.core.column_types import ColumnType
from spectra_workshop.core.preferences import (
    DEFAULT_FORMATS,
    FIXED_GROUPS,
    FORMATTED_GROUPS,
    DataSetPreferences,
    load_preferences,
    parse_format,
    save_preferences,
)

PAGES = ("Data Set", "Graphic", "Calibration", "Validation")
VIEW_LABELS = (("expanded", "Expanded – one column per data point"),
               ("collapsed", "Collapsed – one column with all values of a spectrum"),
               ("hidden", "Hidden – no spectra columns"))
NEW_ENTRY = "New column"
EXAMPLE_DATE = pd.Timestamp("2026-03-07 14:05:09")
EXAMPLE_NUMBERS = (1234.5678, 2.5)


def _group_item(group: ColumnType, movable: bool) -> QListWidgetItem:
    item = QListWidgetItem(group.label)
    item.setBackground(QBrush(QColor(group.color)))
    item.setForeground(QBrush(QColor("black")))
    item.setData(Qt.UserRole, group.name)
    flags = Qt.ItemIsEnabled | (Qt.ItemIsSelectable | Qt.ItemIsDragEnabled if movable else Qt.NoItemFlags)
    item.setFlags(flags)
    return item


class DataSetPage(QWidget):
    """Column group order, spectra view, hidden columns and column formats."""

    validity_changed = Signal(bool)  # False while a column format is not valid

    def __init__(self, prefs: DataSetPreferences, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)

        # 1) Order of the column groups
        order_box = QGroupBox("Order of the column groups")
        order_layout = QGridLayout(order_box)
        order_layout.addWidget(QLabel("Fixed:"), 0, 0, Qt.AlignTop)
        self.fixed_list = QListWidget()
        for group in FIXED_GROUPS:
            self.fixed_list.addItem(_group_item(group, movable=False))
        self.fixed_list.setFocusPolicy(Qt.NoFocus)
        self.fixed_list.setSelectionMode(QAbstractItemView.NoSelection)
        self._fit_height(self.fixed_list)
        order_layout.addWidget(self.fixed_list, 0, 1)
        order_layout.addWidget(QLabel("Then:"), 1, 0, Qt.AlignTop)
        self.order_list = QListWidget()
        self.order_list.setDragDropMode(QAbstractItemView.InternalMove)
        self.order_list.setDefaultDropAction(Qt.MoveAction)
        self.order_list.currentRowChanged.connect(self._update_buttons)
        order_layout.addWidget(self.order_list, 1, 1)
        buttons = QVBoxLayout()
        self.up_button = QPushButton("Move &Up")
        self.up_button.clicked.connect(lambda: self._move(-1))
        self.down_button = QPushButton("Move &Down")
        self.down_button.clicked.connect(lambda: self._move(1))
        buttons.addWidget(self.up_button)
        buttons.addWidget(self.down_button)
        buttons.addStretch()
        order_layout.addLayout(buttons, 1, 2)
        note = QLabel("Drag a group or use the buttons to change the order.")
        note.setStyleSheet("color: gray;")
        order_layout.addWidget(note, 2, 1)
        layout.addWidget(order_box)

        # 2) Spectra view
        view_box = QGroupBox("Spectra view")
        view_layout = QVBoxLayout(view_box)
        self.view_buttons = QButtonGroup(self)
        self._view_radios: dict[str, QRadioButton] = {}
        for key, text in VIEW_LABELS:
            radio = QRadioButton(text)
            self.view_buttons.addButton(radio)
            self._view_radios[key] = radio
            view_layout.addWidget(radio)
        layout.addWidget(view_box)

        # 3) Hidden columns
        hidden_box = QGroupBox("Hidden columns")
        hidden_layout = QGridLayout(hidden_box)
        self.hidden_list = QListWidget()
        self.hidden_list.currentRowChanged.connect(self._update_buttons)
        self.hidden_list.itemChanged.connect(self._update_buttons)
        hidden_layout.addWidget(self.hidden_list, 0, 0)
        hidden_buttons = QVBoxLayout()
        self.add_button = QPushButton("&Add")
        self.add_button.clicked.connect(self._add_hidden)
        self.remove_button = QPushButton("&Remove")
        self.remove_button.clicked.connect(self._remove_hidden)
        hidden_buttons.addWidget(self.add_button)
        hidden_buttons.addWidget(self.remove_button)
        hidden_buttons.addStretch()
        hidden_layout.addLayout(hidden_buttons, 0, 1)
        note = QLabel("Columns with these names are hidden. Upper/lower case does not matter; "
                      "wildcards: * any text, ? one character, # one digit (e.g. \"Client*\"). "
                      "Double-click an entry to edit it.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        hidden_layout.addWidget(note, 1, 0, 1, 2)
        layout.addWidget(hidden_box)

        # 4) Column formats
        format_box = QGroupBox("Column formats")
        format_layout = QGridLayout(format_box)
        self.format_edits: dict[ColumnType, QLineEdit] = {}
        self._examples: dict[ColumnType, QLabel] = {}
        # Fixed widths: otherwise the example column takes all the room. Date/time patterns are
        # longer than number patterns: that field fits "YYYY-MM-DD HH:mm:ss" with some room,
        # and the example to its right stays readable.
        metrics = self.fontMetrics()
        number_width = metrics.horizontalAdvance("0" * 12) + 12
        date_width = metrics.horizontalAdvance("YYYY-MM-DD HH:mm:ss") + 24
        for row, group in enumerate(FORMATTED_GROUPS):
            label = QLabel(group.label + ":")
            edit = QLineEdit()
            edit.setFixedWidth(date_width if group == ColumnType.DATETIME else number_width)
            edit.textChanged.connect(lambda _text, g=group: self._update_example(g))
            label.setBuddy(edit)
            example = QLabel()
            example.setWordWrap(True)  # never wider than the room right of the field
            self.format_edits[group] = edit
            self._examples[group] = example
            format_layout.addWidget(label, row, 0)
            format_layout.addWidget(edit, row, 1, Qt.AlignLeft)
            format_layout.addWidget(example, row, 2)
        format_layout.setColumnStretch(2, 1)
        note = QLabel("Numbers: 0 digit always shown, # digit only if needed, ',' thousands separator, "
                      "E+00 scientific (e.g. #0.##, 0.000, 0.00E+00).\n"
                      "Date/time: YYYY year, MM month, MMM month name, DD day, HH hour, mm minute, ss second.\n"
                      "Only the display changes; the values keep their full precision.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        format_layout.addWidget(note, len(FORMATTED_GROUPS), 0, 1, 3)
        layout.addWidget(format_box)

        note = QLabel("Column order, spectra view and hidden columns are used for data sets imported "
                      "from now on; Excel projects of this program and data sets made from other tables "
                      "keep their own layout. The column formats apply to all open tables at once.")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch()
        self.set_preferences(prefs)

    @staticmethod
    def _fit_height(widget: QListWidget) -> None:
        rows = widget.count()
        height = sum(widget.sizeHintForRow(r) for r in range(rows)) + 2 * widget.frameWidth()
        widget.setFixedHeight(height)
        widget.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def set_preferences(self, prefs: DataSetPreferences) -> None:
        self.order_list.clear()
        for group in prefs.group_order:
            self.order_list.addItem(_group_item(group, movable=True))
        self._fit_height(self.order_list)
        self._view_radios.get(prefs.spectra_view, self._view_radios["collapsed"]).setChecked(True)
        self.hidden_list.clear()
        for name in prefs.hidden_columns:
            self._new_hidden_item(name)
        for group, edit in self.format_edits.items():
            edit.setText(prefs.formats.get(group, DEFAULT_FORMATS[group]))
        self._update_buttons()

    def formats_valid(self) -> bool:
        return all(parse_format(g, e.text()) is not None for g, e in self.format_edits.items())

    def _update_example(self, group: ColumnType) -> None:
        fmt = parse_format(group, self.format_edits[group].text())
        example = self._examples[group]
        if fmt is None:
            example.setText("Invalid format")
            example.setStyleSheet("color: red;")
        else:
            samples = [EXAMPLE_DATE] if group == ColumnType.DATETIME else EXAMPLE_NUMBERS
            texts = [fmt.format(v) for v in samples]
            if group == ColumnType.DATETIME:
                example.setText(f"e.g. {texts[0]}")
            else:
                example.setText("e.g. " + ",  ".join(f"{v} → {t}" for v, t in zip(samples, texts)))
            example.setStyleSheet("color: gray;")
        self.validity_changed.emit(self.formats_valid())

    def preferences(self) -> DataSetPreferences:
        order = [ColumnType[self.order_list.item(r).data(Qt.UserRole)] for r in range(self.order_list.count())]
        view = next(k for k, r in self._view_radios.items() if r.isChecked())
        names = []
        for r in range(self.hidden_list.count()):
            text = self.hidden_list.item(r).text().strip()
            if text and text.casefold() not in (n.casefold() for n in names):
                names.append(text)
        formats = {g: e.text().strip() for g, e in self.format_edits.items()}
        return DataSetPreferences(order, view, names, formats)

    def _move(self, step: int) -> None:
        row = self.order_list.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < self.order_list.count():
            return
        item = self.order_list.takeItem(row)
        self.order_list.insertItem(target, item)
        self.order_list.setCurrentRow(target)

    def _new_hidden_item(self, text: str) -> QListWidgetItem:
        item = QListWidgetItem(text)
        item.setFlags(item.flags() | Qt.ItemIsEditable)
        self.hidden_list.addItem(item)
        return item

    def _add_hidden(self) -> None:
        item = self._new_hidden_item(NEW_ENTRY)
        self.hidden_list.setCurrentItem(item)
        self.hidden_list.editItem(item)

    def _remove_hidden(self) -> None:
        row = self.hidden_list.currentRow()
        if row >= 0:
            self.hidden_list.takeItem(row)
        self._update_buttons()

    def _update_buttons(self, *_args) -> None:
        row = self.order_list.currentRow()
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < self.order_list.count() - 1)
        self.remove_button.setEnabled(self.hidden_list.currentRow() >= 0)


class PreferencesDialog(QDialog):
    applied = Signal(object)  # DataSetPreferences, after Apply or OK

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        layout = QVBoxLayout(self)
        body = QHBoxLayout()
        self.page_list = QListWidget()
        self.page_list.setFixedWidth(130)
        self.stack = QStackedWidget()
        self.data_set_page = DataSetPage(load_preferences())
        for name in PAGES:
            self.page_list.addItem(name)
            if name == "Data Set":
                scroll = QScrollArea()  # on small screens the page does not fit
                scroll.setWidgetResizable(True)
                scroll.setFrameShape(QFrame.NoFrame)
                scroll.setWidget(self.data_set_page)
                self.stack.addWidget(scroll)
            else:
                label = QLabel(f"The {name} settings will follow later.")
                label.setAlignment(Qt.AlignCenter)
                label.setStyleSheet("color: gray;")
                self.stack.addWidget(label)
        self.page_list.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.page_list.setCurrentRow(0)
        body.addWidget(self.page_list)
        body.addWidget(self.stack, 1)
        layout.addLayout(body)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Apply
                                   | QDialogButtonBox.RestoreDefaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.Apply).clicked.connect(self.apply)
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(
            lambda: self.data_set_page.set_preferences(DataSetPreferences()))
        for kind in (QDialogButtonBox.Ok, QDialogButtonBox.Apply):
            button = buttons.button(kind)
            self.data_set_page.validity_changed.connect(button.setEnabled)
            button.setEnabled(self.data_set_page.formats_valid())
        self.buttons = buttons
        layout.addWidget(buttons)
        self.resize(640, 820)

    def apply(self) -> bool:
        """Save the settings and let the main window use them; the dialog stays open."""
        if not self.data_set_page.formats_valid():
            return False
        self.saved = self.data_set_page.preferences()
        save_preferences(self.saved)
        self.applied.emit(self.saved)
        return True

    def accept(self) -> None:
        if self.apply():
            super().accept()
