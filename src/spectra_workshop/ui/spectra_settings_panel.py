"""Dock content for Graphics > Spectra: choose data sets, the selection column and its entries."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QButtonGroup,
    QPushButton,
    QRadioButton,
    QStyle,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from spectra_workshop.ui.data_window import DataWindow
from spectra_workshop.ui.spectra_plot import COLOR_CATEGORY, COLOR_CORRELATION, COLOR_DATASET, MODE_ROW, SpectraPlotWindow
from spectra_workshop.ui.view_icons import copy_icon, pan_icon, reset_view_icon, zoom_in_icon, zoom_out_icon


class SpectraSettingsPanel(QWidget):
    """Settings of the active spectra window. Every change is applied at once."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._window: SpectraPlotWindow | None = None
        self._available: list[DataWindow] = []
        self._updating = False
        self._selecting = False  # the plot is redrawn for a new entry selection

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        layout.addWidget(self._create_toolbar())
        layout.addWidget(self._title("Data Sets"))
        self.dataset_list = QListWidget()
        self.dataset_list.setToolTip("Tick the data sets whose spectra are shown")
        self.dataset_list.itemChanged.connect(self._on_dataset_ticked)
        layout.addWidget(self.dataset_list, 1)

        layout.addWidget(self._title("Choose Spectra By"))
        self.mode_combo = QComboBox()
        # Long column names must not make the dock wide.
        self.mode_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.mode_combo.setMinimumContentsLength(12)
        self.mode_combo.setToolTip("Row index, Sample ID, a categorical, date or reference value column of the data sets")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_selected)
        layout.addWidget(self.mode_combo)

        header = QHBoxLayout()
        self.entries_label = self._title("Entries")
        header.addWidget(self.entries_label, 1)
        self.btn_all = QPushButton("All")
        self.btn_all.setToolTip("Select all entries")
        self.btn_all.clicked.connect(lambda: self.entry_list.selectAll())
        self.btn_none = QPushButton("None")
        self.btn_none.setToolTip("Unselect all entries")
        self.btn_none.clicked.connect(lambda: self.entry_list.clearSelection())
        for btn in (self.btn_all, self.btn_none):
            btn.setAutoDefault(False)
            btn.setMaximumWidth(60)
            header.addWidget(btn)
        layout.addLayout(header)
        self.entry_list = QListWidget()
        self.entry_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.entry_list.setToolTip("Click, Ctrl+click or Shift+click the entries whose spectra are shown")
        self.entry_list.itemSelectionChanged.connect(self._on_entries_selected)
        layout.addWidget(self.entry_list, 3)

        layout.addWidget(self._title("Colors"))
        self.color_group = QButtonGroup(self)
        self.color_buttons = {}
        for mode, text, tip in (
            (COLOR_DATASET, "Color by data set", "One color per data set"),
            (COLOR_CATEGORY, "Color by chosen column",
             "Colors by the column chosen above:\n"
             "category: one color per entry; date or reference value: a color gradient\n"
             "(up to 10 spectra each with its own legend entry, more in value ranges)"),
            (COLOR_CORRELATION, "Color by correlation",
             "All spectra gray; a red line shows the correlation (r, right axis)\n"
             "of the values at each wavelength with the chosen reference value"),
        ):
            button = QRadioButton(text)
            button.setToolTip(tip)
            self.color_group.addButton(button)
            self.color_buttons[mode] = button
            layout.addWidget(button)
        self.color_group.buttonToggled.connect(self._on_color_mode_toggled)
        reference_row = QHBoxLayout()
        reference_row.setContentsMargins(22, 0, 0, 0)  # indented under its radio button
        self.reference_combo = QComboBox()
        self.reference_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.reference_combo.setMinimumContentsLength(12)
        self.reference_combo.setToolTip("Reference value the spectra are correlated with")
        self.reference_combo.currentIndexChanged.connect(self._on_reference_selected)
        reference_row.addWidget(self.reference_combo)
        layout.addLayout(reference_row)

        self.ignored_check = QCheckBox("Show ignored samples")
        self.ignored_check.toggled.connect(self._on_ignored_toggled)
        layout.addWidget(self.ignored_check)

        self.info_label = QLabel()
        self.info_label.setStyleSheet("color: #606060;")
        layout.addWidget(self.info_label)

        # Applying a selection redraws the plot: wait until Shift+click/drag selection settles.
        self._apply_timer = QTimer(self)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(60)
        self._apply_timer.timeout.connect(self._apply_entries)
        self.set_window(None)

    def _create_toolbar(self) -> QToolBar:
        bar = QToolBar("Spectra Plot", self)
        bar.setIconSize(QSize(20, 20))

        def action(icon, text, tip, slot, checkable=False):
            act = QAction(icon, text, self, checkable=checkable)
            act.setToolTip(tip)
            act.triggered.connect(slot)
            bar.addAction(act)
            return act

        self.act_reset = action(reset_view_icon(), "Reset", "Reset: show all spectra again",
                                lambda: self._plot_call(lambda w: w.plot.reset_zoom()))
        bar.addSeparator()
        self.act_zoom_in = action(zoom_in_icon(), "Zoom In", "Zoom in (Ctrl+mouse wheel up)",
                                  lambda: self._plot_call(lambda w: w.plot.zoom_in()))
        self.act_zoom_out = action(zoom_out_icon(), "Zoom Out", "Zoom out (Ctrl+mouse wheel down)",
                                   lambda: self._plot_call(lambda w: w.plot.zoom_out()))
        self.act_pan = action(pan_icon(), "Pan", "Pan: drag the plot with the mouse to move the view\n"
                              "(also possible with the middle mouse button)", self._on_pan_toggled,
                              checkable=True)
        bar.addSeparator()
        self.act_save = action(self.style().standardIcon(QStyle.SP_DialogSaveButton), "Save Image...",
                               "Save the plot as image (*.png, *.jpg, *.bmp)",
                               lambda: self._plot_call(lambda w: w.save_image()))
        self.act_copy = action(copy_icon(), "Copy", "Copy the plot to the clipboard",
                               lambda: self._plot_call(lambda w: w.copy_image()))
        return bar

    def _plot_call(self, func) -> None:
        if self._window is not None:
            func(self._window)

    def _on_pan_toggled(self, on: bool) -> None:
        if self._window is not None:
            self._window.plot.set_pan_mode(on)

    @staticmethod
    def _title(text: str) -> QLabel:
        label = QLabel(text)
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        return label

    # ------------------------------------------------------------- binding
    def set_available_datasets(self, datasets: list[DataWindow]) -> None:
        """All open data sets that have spectra (in creation order)."""
        self._available = list(datasets)
        self._fill_datasets()

    def set_window(self, window: SpectraPlotWindow | None) -> None:
        if self._window is not None:
            try:
                self._window.settings_changed.disconnect(self._refresh)
            except (RuntimeError, TypeError):  # window already deleted
                pass
        self._window = window
        if window is not None:
            window.settings_changed.connect(self._refresh)
        self.setEnabled(window is not None)
        self.act_pan.setChecked(bool(window and window.plot.pan_mode))
        self._refresh()

    # ------------------------------------------------------------- refresh
    def _refresh(self) -> None:
        win = self._window
        if self._selecting:  # keep the entry list (and its scroll position) as it is
            self.info_label.setText(self._info_text())
            return
        self._fill_datasets()
        self._fill_modes()
        self._fill_entries()
        self._updating = True
        self.ignored_check.setChecked(bool(win and win.show_ignored))
        self._updating = False
        self._fill_colors()
        self.info_label.setText(self._info_text())

    def _info_text(self) -> str:
        win = self._window
        if win is None:
            return ""
        text = f"{win.line_count} spectra shown"
        if win.color_mode == COLOR_CORRELATION and win.correlation_info:
            text += "\n" + win.correlation_info
        return text

    def _fill_colors(self) -> None:
        self._updating = True
        win = self._window
        if win is not None:
            self.color_buttons[win.color_mode].setChecked(True)
        self.reference_combo.clear()
        refs = win.available_references() if win else []
        if refs:
            self.reference_combo.addItems(refs)
            self.reference_combo.setCurrentIndex(max(self.reference_combo.findText(win.reference or ""), 0))
        else:
            self.reference_combo.addItem("(no reference columns)")
        self.reference_combo.setEnabled(bool(refs) and win is not None
                                        and win.color_mode == COLOR_CORRELATION)
        self._updating = False

    def _fill_datasets(self) -> None:
        self._updating = True
        self.dataset_list.clear()
        chosen = self._window.datasets if self._window else []
        for ds in self._available:
            item = QListWidgetItem(ds.windowTitle())
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if any(ds is c for c in chosen) else Qt.Unchecked)
            item.setToolTip(str(ds.source_path))
            item.setData(Qt.UserRole, ds)
            self.dataset_list.addItem(item)
        self._updating = False

    def _fill_modes(self) -> None:
        self._updating = True
        self.mode_combo.clear()
        if self._window is not None:
            for mode, label in self._window.available_modes():
                self.mode_combo.addItem(label, mode)
            index = self.mode_combo.findData(self._window.mode)
            self.mode_combo.setCurrentIndex(max(index, 0))
        self._updating = False

    def _fill_entries(self) -> None:
        self._updating = True
        self.entry_list.clear()
        win = self._window
        entries = win.entries() if win else []
        counted = win is not None and win.mode != MODE_ROW
        for key, count in entries:
            text = f"{key}   ({count})" if counted and count > 1 else key
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, key)
            self.entry_list.addItem(item)
            if win.selected is None or key in win.selected:
                item.setSelected(True)
        self._updating = False
        self._update_entries_label()

    def _update_entries_label(self) -> None:
        total = self.entry_list.count()
        chosen = len(self.entry_list.selectedItems())
        self.entries_label.setText(f"Entries ({chosen} of {total} selected)" if total else "Entries")

    # ---------------------------------------------------------------- input
    def _on_dataset_ticked(self, _item: QListWidgetItem) -> None:
        if self._updating or self._window is None:
            return
        chosen = [self.dataset_list.item(i).data(Qt.UserRole) for i in range(self.dataset_list.count())
                  if self.dataset_list.item(i).checkState() == Qt.Checked]
        # Called from the itemChanged signal: rebuild the list afterwards, not inside it.
        QTimer.singleShot(0, lambda: self._window and self._window.set_datasets(chosen))

    def _on_mode_selected(self, _index: int) -> None:
        if self._updating or self._window is None:
            return
        self._window.set_mode(self.mode_combo.currentData())

    def _on_entries_selected(self) -> None:
        if self._updating:
            return
        self._update_entries_label()
        self._apply_timer.start()

    def _apply_entries(self) -> None:
        if self._window is None:
            return
        keys = {item.data(Qt.UserRole) for item in self.entry_list.selectedItems()}
        all_keys = len(keys) == self.entry_list.count()
        self._selecting = True
        try:
            self._window.set_selected(None if all_keys else keys)
        finally:
            self._selecting = False

    def _on_color_mode_toggled(self, button, checked: bool) -> None:
        if self._updating or not checked or self._window is None:
            return
        mode = next(m for m, b in self.color_buttons.items() if b is button)
        self._window.set_color_mode(mode)

    def _on_reference_selected(self, _index: int) -> None:
        if self._updating or self._window is None or not self.reference_combo.isEnabled():
            return
        self._window.set_reference(self.reference_combo.currentText())

    def _on_ignored_toggled(self, on: bool) -> None:
        if not self._updating and self._window is not None:
            self._window.set_show_ignored(on)
