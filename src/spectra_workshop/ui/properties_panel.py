"""Properties dock content: file info, spectral range and editable column groups."""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from spectra_workshop.core.column_types import ColumnType
from spectra_workshop.ui.data_window import SPECTRA_COLLAPSED, SPECTRA_EXPANDED, SPECTRA_HIDDEN, DataWindow
from spectra_workshop.fileio.winisi import FILE_ID, HEADER_TEXT_FIELDS, MASTER_NO, MOISTURE_BASES, MOISTURE_BASIS, SERIAL_NO

# File header fields (e.g. of WinISI files) in display order; shown only when present.
HEADER_FIELDS_BEFORE_ROWS = ["File Date", FILE_ID, MASTER_NO, SERIAL_NO, "Instrument Model"]
EDITABLE_HEADER_FIELDS = {FILE_ID, MASTER_NO, SERIAL_NO}
# Groups fixed by the import; not listed in the Column Groups table.
FIXED_TYPES = (ColumnType.SAMPLE_ID, ColumnType.SPECTRA, ColumnType.IGNORED)

# Groups the user can assign. Sample ID and Spectra are fixed by the import rules.
EDITABLE_TYPES = [
    ColumnType.DATETIME,
    ColumnType.REFERENCE,
    ColumnType.ESTIMATE,
    ColumnType.MD_VALUE,
    ColumnType.CATEGORY,
]
_TYPE_BY_LABEL = {t.label: t for t in ColumnType}
_BLACK = QBrush(QColor("black"))
_GRAY = QBrush(QColor("#7a7a7a"))


def color_icon(color: str, size: int = 12) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


class RowDelegate(QStyledItemDelegate):
    """Paints rows in their group color; selected rows clearly stand out.

    The standard selection highlight is hard to see on top of the item colors,
    so selected rows get a darker shade of their color, bold text and a border.
    """

    def paint(self, painter: QPainter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        selected = bool(opt.state & QStyle.State_Selected)
        opt.state &= ~(QStyle.State_Selected | QStyle.State_HasFocus)

        base = index.data(Qt.BackgroundRole)
        color = base.color() if isinstance(base, QBrush) else opt.palette.base().color()
        if selected:
            # Tint the group color with the selection color (still recognizable as its group).
            hl = opt.palette.highlight().color()
            a = 0.35
            color = QColor(
                round(color.red() * (1 - a) + hl.red() * a),
                round(color.green() * (1 - a) + hl.green() * a),
                round(color.blue() * (1 - a) + hl.blue() * a),
            )
            opt.font.setBold(True)
        opt.backgroundBrush = QBrush(color)
        painter.fillRect(opt.rect, color)
        self.paint_content(painter, opt, index)

        if selected:
            painter.save()
            pen = QPen(opt.palette.highlight().color(), 2)
            painter.setPen(pen)
            r = opt.rect.adjusted(1, 1, -1, -1)
            painter.drawLine(r.topLeft(), r.topRight())
            painter.drawLine(r.bottomLeft(), r.bottomRight())
            if index.column() == 0:
                painter.drawLine(r.topLeft(), r.bottomLeft())
            if index.column() == index.model().columnCount() - 1:
                painter.drawLine(r.topRight(), r.bottomRight())
            painter.restore()

    def paint_content(self, painter: QPainter, opt: QStyleOptionViewItem, index) -> None:
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)


class GroupDelegate(RowDelegate):
    """Group column: shows a drop-down arrow and edits with a combo box."""

    ARROW_WIDTH = 16

    def paint_content(self, painter: QPainter, opt: QStyleOptionViewItem, index) -> None:
        text_opt = QStyleOptionViewItem(opt)
        text_opt.rect = opt.rect.adjusted(0, 0, -self.ARROW_WIDTH, 0)
        super().paint_content(painter, text_opt, index)
        # Small drop-down triangle (drawn, so it does not depend on the font).
        cx = opt.rect.right() - self.ARROW_WIDTH // 2
        cy = opt.rect.center().y() + 1
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#404040"))
        painter.drawPolygon(QPolygonF([QPointF(cx - 4, cy - 2), QPointF(cx + 4, cy - 2), QPointF(cx, cy + 3)]))
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setWidth(size.width() + self.ARROW_WIDTH + 4)
        return size

    def createEditor(self, parent, option, index):
        combo = QComboBox(parent)
        for t in EDITABLE_TYPES:
            combo.addItem(color_icon(t.color), t.label)
        # Apply the choice as soon as it is picked, without an extra click elsewhere.
        combo.activated.connect(lambda _=0, c=combo: (self.commitData.emit(c), self.closeEditor.emit(c)))
        return combo

    def setEditorData(self, editor: QComboBox, index) -> None:
        editor.setCurrentText(index.data(Qt.DisplayRole))
        editor.showPopup()

    def setModelData(self, editor: QComboBox, model, index) -> None:
        model.setData(index, editor.currentText(), Qt.DisplayRole)


# The Column Groups table keeps at least this height; the information above it gets a
# scroll bar when the dock is too low for both.
MIN_TABLE_HEIGHT = 220
# Minimum width of the panel: wide enough for the Column Groups table (column name and
# group side by side) and the Spectra View options.
MIN_PANEL_WIDTH = 240


class FitScrollArea(QScrollArea):
    """Scroll area as high as its content when there is room (QScrollArea caps its size
    hint), smaller with a vertical scroll bar when there is not."""

    def sizeHint(self):
        hint = super().sizeHint()
        widget = self.widget()
        if widget is not None:
            hint.setHeight(widget.sizeHint().height() + 2 * self.frameWidth())
        return hint

    def minimumSizeHint(self):
        # Only the height may shrink: the dock stays as wide as the information needs,
        # plus the scroll bar, so the Column Groups table below keeps its width too.
        hint = super().minimumSizeHint()
        widget = self.widget()
        if widget is not None:
            hint.setWidth(widget.minimumSizeHint().width() + self.verticalScrollBar().sizeHint().width()
                          + 2 * self.frameWidth())
        hint.setHeight(min(80, self.sizeHint().height()))
        return hint


class PropertiesPanel(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._window: DataWindow | None = None
        self._updating = False

        self.file_label = self._value_label()
        self.folder_label = self._value_label()
        self.folder_label.setWordWrap(True)
        self.rows_label = self._value_label()
        self.rows_caption = QLabel()
        self.ignored_label = self._value_label()
        self.segments_label = self._value_label()
        self.range_label = self._value_label()
        self.points_label = self._value_label()

        # Spectra display: one column per data point, one text column per row, or hidden.
        self.spectra_view = QWidget()
        view_layout = QHBoxLayout(self.spectra_view)
        view_layout.setContentsMargins(0, 0, 0, 0)
        self.expanded_button = QRadioButton("Expanded")
        self.expanded_button.setToolTip("One column per data point")
        self.collapsed_button = QRadioButton("Collapsed")
        self.collapsed_button.setToolTip("One text column per row: all values separated by commas")
        self.hide_spectra_button = QRadioButton("Hide")
        self.hide_spectra_button.setToolTip("Do not show the spectra in the table")
        self.spectra_view_buttons = {
            SPECTRA_EXPANDED: self.expanded_button,
            SPECTRA_COLLAPSED: self.collapsed_button,
            SPECTRA_HIDDEN: self.hide_spectra_button,
        }
        self.spectra_view_group = QButtonGroup(self)
        for view, button in self.spectra_view_buttons.items():
            self.spectra_view_group.addButton(button)
            view_layout.addWidget(button)
            button.toggled.connect(lambda on, v=view: on and self._on_spectra_view_selected(v))
        view_layout.addStretch(1)
        self.expanded_button.setChecked(True)

        # Display order of the rows (a click on a column header of the table sorts the display).
        self.sort_widget = QWidget()
        sort_layout = QHBoxLayout(self.sort_widget)
        sort_layout.setContentsMargins(0, 0, 0, 0)
        self.original_order_button = QPushButton("Original Order")
        self.original_order_button.setToolTip("Show the rows in the order of the table again")
        self.original_order_button.clicked.connect(self._on_original_order)
        self.apply_order_button = QPushButton("Apply Order")
        self.apply_order_button.setToolTip("Sort the table itself in the order shown (Undo: Ctrl+Z)")
        self.apply_order_button.clicked.connect(self._on_apply_order)
        sort_layout.addWidget(self.original_order_button)
        sort_layout.addWidget(self.apply_order_button)
        sort_layout.addStretch(1)
        self.sort_label = self._value_label()
        self.sort_label.setWordWrap(True)

        # Header fields: read-only labels, or line edits for the editable text fields.
        self.header_widgets: dict[str, QLabel | QLineEdit] = {}
        for name in HEADER_FIELDS_BEFORE_ROWS:
            if name in EDITABLE_HEADER_FIELDS:
                size = HEADER_TEXT_FIELDS[name][1]
                edit = QLineEdit()
                edit.setMaxLength(size)
                edit.setToolTip(f"{name} (max. {size} characters)")
                edit.textEdited.connect(lambda text, n=name: self._on_header_edited(n, text))
                self.header_widgets[name] = edit
            else:
                self.header_widgets[name] = self._value_label()

        # Moisture basis of the lab values (WinISI files): Dry Matter or As Received.
        self.moisture_combo = QComboBox()
        self.moisture_combo.addItems(MOISTURE_BASES)
        self.moisture_combo.setToolTip("Moisture basis of the lab values, saved in the WinISI file header")
        self.moisture_combo.activated.connect(self._on_moisture_selected)

        self.form = form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        form.addRow("<b>File:</b>", self.file_label)
        form.addRow("<b>Folder:</b>", self.folder_label)
        for name, widget in self.header_widgets.items():
            form.addRow(f"<b>{name}:</b>", widget)
        form.addRow(f"<b>{MOISTURE_BASIS}:</b>", self.moisture_combo)
        form.addRow(self.rows_caption, self.rows_label)
        form.addRow("<b>Ignored:</b>", self.ignored_label)
        form.addRow("<b>Sorted by:</b>", self.sort_label)
        form.addRow("<b>Order:</b>", self.sort_widget)
        form.addRow("<b>Segments:</b>", self.segments_label)
        form.addRow("<b>Range:</b>", self.range_label)
        form.addRow("<b>No. Data Points:</b>", self.points_label)
        form.addRow("<b>Spectra View:</b>", self.spectra_view)

        self.groups_title = QLabel("<b>Column Groups</b>")
        self.legend_label = QLabel()
        self.legend_label.setWordWrap(True)
        hint = QLabel("Double-click a group to change it. Right-click to change the group "
                      "of the selected columns, to rename, hide, show or delete them.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")

        self.columns_table = QTableWidget(0, 2)
        self.columns_table.setHorizontalHeaderLabels(["Column", "Group"])
        self.columns_table.verticalHeader().setVisible(False)
        self.columns_table.verticalHeader().setDefaultSectionSize(22)
        self.columns_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.columns_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.columns_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.columns_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.columns_table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.columns_table.setItemDelegateForColumn(0, RowDelegate(self.columns_table))
        self.columns_table.setItemDelegateForColumn(1, GroupDelegate(self.columns_table))
        self.columns_table.setShowGrid(False)

        self.act_delete = QAction(
            self.style().standardIcon(QStyle.SP_TrashIcon), "Delete Columns...", self.columns_table
        )
        self.act_delete.setShortcut(QKeySequence.Delete)
        self.act_delete.setShortcutContext(Qt.WidgetShortcut)
        self.act_delete.triggered.connect(self._delete_selected)
        self.columns_table.addAction(self.act_delete)
        self.columns_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.columns_table.customContextMenuRequested.connect(self._show_context_menu)
        self.columns_table.itemChanged.connect(self._on_item_changed)
        self.columns_table.currentCellChanged.connect(self._on_current_cell_changed)

        info = QWidget()
        form.setContentsMargins(0, 0, 4, 0)  # room for the scroll bar
        info.setLayout(form)
        self.info_area = FitScrollArea()
        self.info_area.setWidget(info)
        self.info_area.setWidgetResizable(True)
        self.info_area.setFrameShape(QScrollArea.NoFrame)
        self.info_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.info_area.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.columns_table.setMinimumHeight(MIN_TABLE_HEIGHT)
        self.setMinimumWidth(MIN_PANEL_WIDTH)

        layout = QVBoxLayout(self)
        layout.addWidget(self.info_area)
        layout.addSpacing(8)
        layout.addWidget(self.groups_title)
        layout.addWidget(self.legend_label)
        layout.addWidget(hint)
        layout.addWidget(self.columns_table)  # Expanding: gets the room the information leaves

        self.set_window(None)

    @staticmethod
    def _value_label() -> QLabel:
        label = QLabel()
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        return label

    # ------------------------------------------------------------ public API
    def set_window(self, window: DataWindow | None) -> None:
        if window is not None and window is self._window:
            return  # same window re-activated: keep list position and selection
        if self._window is not None:
            try:
                self._window.column_types_changed.disconnect(self._update_legend)
                self._window.columns_deleted.disconnect(self._fill_table)
                self._window.columns_deleted.disconnect(self._update_ignored)
                self._window.values_changed.disconnect(self._update_ignored)
                self._window.data_reset.disconnect(self._on_data_reset)
                self._window.sort_changed.disconnect(self._update_sort)
            except (RuntimeError, TypeError):
                pass  # window already deleted
        self._window = window

        enabled = window is not None
        for widget in (self.groups_title, self.legend_label, self.columns_table):
            widget.setEnabled(enabled)
        if window is None:
            for label in (self.file_label, self.folder_label, self.rows_label,
                          self.range_label, self.points_label, self.legend_label):
                label.clear()
            self._show_header({})
            self._update_spectra_view()
            self._update_sort()
            self.columns_table.setRowCount(0)
            return

        window.column_types_changed.connect(self._update_legend)
        window.columns_deleted.connect(self._fill_table)
        window.columns_deleted.connect(self._update_ignored)
        window.values_changed.connect(self._update_ignored)
        window.data_reset.connect(self._on_data_reset)
        window.sort_changed.connect(self._update_sort)
        self.file_label.setText(window.source_path.name)
        self.folder_label.setText(str(window.source_path.parent))
        self.rows_label.setText(str(window.df.shape[0]))
        self._show_header(window.file_header)
        self._update_spectra_view()
        axis = window.spectral_axis()
        self.range_label.setText(axis.range_text() if axis else "–")
        self.points_label.setText(str(axis.points) if axis else "0")
        self._fill_table()
        self._update_legend()
        self._update_sort()

    def _on_data_reset(self) -> None:
        """Rows deleted or undo/redo: show everything of the window again."""
        window = self._window
        self.set_window(None)
        self.set_window(window)

    # -------------------------------------------------------------- internals
    def _show_header(self, header: dict) -> None:
        """Show the header fields of the file; rows without a value are hidden."""
        for name, widget in self.header_widgets.items():
            self.form.setRowVisible(widget, name in header)
            text = str(header.get(name, ""))
            widget.setText(text)
            if isinstance(widget, QLineEdit):
                widget.setCursorPosition(0)
            else:
                widget.setToolTip(text)
        basis = header.get(MOISTURE_BASIS)
        self.form.setRowVisible(self.moisture_combo, basis in MOISTURE_BASES)
        if basis in MOISTURE_BASES:
            self.moisture_combo.setCurrentText(basis)
        # Files with a header (WinISI) call the rows "Samples".
        self.rows_caption.setText("<b>Samples:</b>" if header else "<b>Rows:</b>")
        segments = header.get("Segments") or []
        self.form.setRowVisible(self.segments_label, bool(segments))
        lines = [str(len(segments))] + [f"{i}: {t}" for i, t in enumerate(segments, 1)]
        self.segments_label.setText("\n".join(lines) if segments else "")
        self._update_ignored()
        # Rows were shown or hidden: let the layout use the new height of the information.
        self.info_area.updateGeometry()

    def _update_ignored(self) -> None:
        count = self._window.ignored_count() if self._window is not None else None
        self.form.setRowVisible(self.ignored_label, count is not None)
        self.ignored_label.setText("" if count is None else str(count))

    def _update_spectra_view(self) -> None:
        win = self._window
        has_spectra = win is not None and win.has_spectra()
        self.spectra_view.setEnabled(has_spectra)
        view = win.spectra_view if has_spectra else SPECTRA_EXPANDED
        for button in self.spectra_view_buttons.values():
            button.blockSignals(True)
        self.spectra_view_buttons[view].setChecked(True)
        for button in self.spectra_view_buttons.values():
            button.blockSignals(False)

    def _update_sort(self) -> None:
        win = self._window
        column = win.sort_column if win is not None else None
        sorted_ = column is not None
        self.original_order_button.setEnabled(sorted_)
        self.apply_order_button.setEnabled(sorted_)
        self.sort_widget.setEnabled(win is not None)
        if sorted_:
            direction = "descending" if win.sort_descending else "ascending"
            self.sort_label.setText(f"{win.df.columns[column]} ({direction})")
        else:
            self.sort_label.setText("– (original order)" if win is not None else "")

    def _on_original_order(self) -> None:
        if self._window is not None:
            self._window.set_sort(None)

    def _on_apply_order(self) -> None:
        if self._window is not None:
            self._window.apply_display_order()

    def _on_spectra_view_selected(self, view: str) -> None:
        if self._window is not None and self._window.has_spectra():
            self._window.set_spectra_view(view)

    def _on_moisture_selected(self, _index: int) -> None:
        if self._window is not None:
            self._window.set_header_value(MOISTURE_BASIS, self.moisture_combo.currentText())

    def _on_header_edited(self, name: str, text: str) -> None:
        if self._window is not None:
            self._window.set_header_value(name, text)

    def _fill_table(self) -> None:
        win = self._window
        self._updating = True
        table = self.columns_table
        table.setRowCount(0)
        for col, (name, col_type) in enumerate(zip(win.df.columns, win.column_types)):
            if col_type in FIXED_TYPES:
                continue
            row = table.rowCount()
            table.insertRow(row)
            name_item = QTableWidgetItem(str(name))
            name_item.setFlags(name_item.flags() & ~Qt.ItemIsEditable)
            name_item.setData(Qt.UserRole, col)
            table.setItem(row, 0, name_item)
            table.setItem(row, 1, QTableWidgetItem(col_type.label))
            self._paint_row(row)
        self._updating = False

    def _column_of_row(self, row: int) -> int:
        return self.columns_table.item(row, 0).data(Qt.UserRole)

    def _paint_row(self, row: int) -> None:
        """Color a row by its group; hidden columns get gray italic text."""
        col = self._column_of_row(row)
        name = str(self._window.df.columns[col])
        col_type = self._window.column_types[col]
        hidden = self._window.is_column_hidden(col)
        was_updating, self._updating = self._updating, True

        brush = QBrush(QColor(col_type.color))
        for c in range(2):
            item = self.columns_table.item(row, c)
            item.setBackground(brush)
            item.setForeground(_GRAY if hidden else _BLACK)
            font = item.font()
            font.setItalic(hidden)
            item.setFont(font)
        name_item = self.columns_table.item(row, 0)
        name_item.setText(f"{name}  (hidden)" if hidden else name)
        name_item.setToolTip(f"{name}\nHidden in the table" if hidden else name)
        self._updating = was_updating

    def _update_legend(self) -> None:
        if self._window is None:
            return
        parts = [
            f'<span style="background-color:{t.color}; color:black;">&nbsp;{t.label}: {n}&nbsp;</span>'
            for t, n in self._window.type_counts()
            if t not in FIXED_TYPES
        ]
        hidden = self._window.hidden_count()
        if hidden:
            parts.append(f'<span style="color:gray;"><i>Hidden: {hidden}</i></span>')
        self.legend_label.setText(" ".join(parts))

    def _set_group(self, row: int, col_type: ColumnType) -> None:
        column = self._column_of_row(row)
        self._updating = True
        self.columns_table.item(row, 1).setText(col_type.label)
        self._updating = False
        self._window.set_column_type(column, col_type)
        self._paint_row(row)

    def _set_hidden(self, rows: list[int], hidden: bool) -> None:
        self._window.set_columns_hidden([self._column_of_row(r) for r in rows], hidden)
        for r in rows:
            self._paint_row(r)
        self._update_legend()

    def _show_all_hidden(self) -> None:
        rows = [r for r in range(self.columns_table.rowCount())
                if self._window.is_column_hidden(self._column_of_row(r))]
        self._set_hidden(rows, False)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating or self._window is None or item.column() != 1:
            return
        col_type = _TYPE_BY_LABEL.get(item.text())
        if col_type is not None:
            self._set_group(item.row(), col_type)

    def _on_current_cell_changed(self, row: int, *_args) -> None:
        if self._window is not None and row >= 0:
            self._window.show_column(self.columns_table.item(row, 0).data(Qt.UserRole))

    def _selected_rows(self) -> list[int]:
        return sorted({index.row() for index in self.columns_table.selectionModel().selectedRows()})

    def _show_context_menu(self, pos) -> None:
        rows = self._selected_rows()
        if self._window is None or not rows:
            return
        menu = QMenu(self)
        group_menu = menu.addMenu(f"Set Group ({len(rows)} column{'s' if len(rows) > 1 else ''})")
        for t in EDITABLE_TYPES:
            action = QAction(color_icon(t.color), t.label, group_menu)
            action.triggered.connect(lambda _=False, t=t: [self._set_group(r, t) for r in rows])
            group_menu.addAction(action)
        menu.addSeparator()
        act_rename = menu.addAction("Rename Column...")
        act_rename.setStatusTip("Change the name of the column")
        act_rename.setEnabled(len(rows) == 1)
        act_rename.triggered.connect(lambda: self._rename(rows[0]))
        menu.addSeparator()

        hidden_rows = [r for r in rows if self._window.is_column_hidden(self._column_of_row(r))]
        visible_rows = [r for r in rows if r not in hidden_rows]
        act_hide = menu.addAction("Hide Columns")
        act_hide.setStatusTip("Hide the selected columns in the table without deleting them")
        act_hide.setEnabled(bool(visible_rows))
        act_hide.triggered.connect(lambda: self._set_hidden(visible_rows, True))
        act_show = menu.addAction("Show Columns")
        act_show.setStatusTip("Show the selected hidden columns again")
        act_show.setEnabled(bool(hidden_rows))
        act_show.triggered.connect(lambda: self._set_hidden(hidden_rows, False))
        act_show_all = menu.addAction(f"Show All Hidden Columns ({self._window.hidden_count()})")
        act_show_all.setEnabled(self._window.hidden_count() > 0)
        act_show_all.triggered.connect(self._show_all_hidden)

        menu.addSeparator()
        menu.addAction(self.act_delete)
        menu.exec(self.columns_table.viewport().mapToGlobal(pos))

    def _rename(self, row: int) -> None:
        win = self._window
        if win is None:
            return
        column = self._column_of_row(row)
        old = str(win.df.columns[column])
        name, ok = QInputDialog.getText(self, "Rename Column", "New name of the column:", text=old)
        name = name.strip()
        if not ok or not name or name == old:
            return
        if name in {str(c) for i, c in enumerate(win.df.columns) if i != column}:
            QMessageBox.warning(self, "Rename Column", f"The table already has a column '{name}'.")
            return
        win.rename_column(column, name)
        self._paint_row(row)
        self._update_sort()

    def _delete_selected(self) -> None:
        rows = self._selected_rows()
        if self._window is None or not rows:
            return
        names = [str(self._window.df.columns[self._column_of_row(r)]) for r in rows]
        listing = "\n".join(f"  • {n}" for n in names[:15])
        if len(names) > 15:
            listing += f"\n  ... and {len(names) - 15} more"
        answer = QMessageBox.question(
            self,
            "Delete Columns",
            f"Delete {len(names)} column{'s' if len(names) > 1 else ''} from the table?\n\n"
            f"{listing}\n\nThe file on disk is not changed.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        columns = [self.columns_table.item(r, 0).data(Qt.UserRole) for r in rows]
        self._window.delete_columns(columns)  # triggers _fill_table via columns_deleted
