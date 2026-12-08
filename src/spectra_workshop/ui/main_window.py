"""Main application window: menu bar, toolbar, status bar, docks and MDI area."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from PySide6.QtCore import QEvent, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QUndoGroup
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMdiArea,
    QMdiSubWindow,
    QMessageBox,
    QStyle,
    QTabWidget,
    QToolBar,
)

from spectra_workshop.core.column_types import (
    COLUMN_GROUPS_ATTR,
    FILE_HEADER_ATTR,
    HIDDEN_COLUMNS_ATTR,
    IGNORED_COLUMNS_ATTR,
    SPECTRA_VIEW_ATTR,
    TITLE_ATTR,
    WINISI_RAW_ATTR,
    ColumnType,
)
from spectra_workshop.ui.dialogs.average_dialog import AverageDialog, average_groups
from spectra_workshop.ui.data_window import DataWindow
from spectra_workshop.ui.dialogs.merge_dialog import MergeDialog, merge_tables
from spectra_workshop.fileio.excel_io import LAYOUT_COLLAPSED, read_excel_file, write_excel, write_workbook
from spectra_workshop.ui.dialogs.export_dialogs import ExcelExportDialog
from spectra_workshop.fileio.jcamp import read_jcamp_file
from spectra_workshop.ui.dialogs.preferences_dialog import PreferencesDialog
from spectra_workshop.core.prediction import read_equations
from spectra_workshop.ui.dialogs.prediction_dialog import PredictionDialog, add_prediction_columns, run_prediction
from spectra_workshop.ui.validation_window import EquationInfo, ValidationSettingsPanel, ValidationWindow
from spectra_workshop.ui.properties_panel import PropertiesPanel
from spectra_workshop.ui.math_treatments_panel import MathTreatmentsPanel
from spectra_workshop.ui.spectra_plot import SpectraPlotWindow
from spectra_workshop.ui.spectra_settings_panel import SpectraSettingsPanel
from spectra_workshop.ui.dialogs.select_dialogs import (
    SelectByRowIndexDialog,
    SelectBySampleInfosDialog,
    SelectIthSampleDialog,
    SelectRandomSamplesDialog,
)
from spectra_workshop.ui.view_icons import cascade_icon, import_data_icon, spectra_icon, table_icon, tabbed_icon, tile_icon
from spectra_workshop.fileio.eqa import read_eqa_file
from spectra_workshop.fileio.winisi import read_winisi_file
from spectra_workshop.fileio.winisi_writer import default_extension, stored_as_received, write_winisi

APP_NAME = "SpectraWorkshop"

VIEW_CASCADE = "cascade"
VIEW_TILE = "tile"
VIEW_TABBED = "tabbed"

MDI_TAB_STYLE = """
QTabBar::tab {
    background: #e2e2e2;
    color: #505050;
    border: 1px solid #b4b4b4;
    border-top: none;
    padding: 4px 10px 5px 10px;
    margin-right: -1px;
    min-width: 80px;
}
QTabBar::tab:hover:!selected {
    background: #eeeeee;
    color: #202020;
}
QTabBar::tab:selected {
    background: #ffffff;
    color: #000000;
    font-weight: bold;
    border-bottom: 3px solid palette(highlight);
    padding-bottom: 3px;
}
"""


def read_csv_file(path: Path) -> pd.DataFrame:
    """Read a CSV file into a DataFrame. Detects the delimiter automatically."""
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return pd.read_csv(path, sep=None, engine="python", encoding=encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
    raise last_error  # type: ignore[misc]


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1200, 800)
        self.settings = QSettings()
        self.project_path: Path | None = None  # workbook of the current project
        self.project_layout = LAYOUT_COLLAPSED  # how the project saves its spectra

        # --- Central MDI area -------------------------------------------------
        self.mdi = QMdiArea(self)
        self.mdi.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.mdi.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.mdi.setTabPosition(QTabWidget.South)  # Excel-like sheet tabs at the bottom
        self.mdi.setTabsClosable(True)
        self.mdi.setTabsMovable(True)
        self.mdi.setDocumentMode(True)
        # Native tab styles barely mark the active sheet tab: make it stand out like in Excel.
        self.mdi.setStyleSheet(MDI_TAB_STYLE)
        self.mdi.subWindowActivated.connect(self._on_subwindow_activated)
        self.setCentralWidget(self.mdi)

        self._create_actions()
        self._create_menus()
        self._create_toolbar()
        self._create_docks()
        self._create_statusbar()
        self._restore_settings()
        self._update_actions()
        self._update_title()

    # ------------------------------------------------------------------ setup
    def _icon(self, standard_pixmap):
        return self.style().standardIcon(standard_pixmap)

    def _create_actions(self) -> None:
        self.act_import_data = QAction(import_data_icon(), "Import &Data Set...", self)
        self.act_import_data.setShortcut(QKeySequence("Ctrl+I"))
        self.act_import_data.setStatusTip(
            "Import a data set: CSV, JCAMP-DX, WinISI or Excel file, chosen by its file type")
        self.act_import_data.triggered.connect(self.import_data_set)

        self.act_import_csv = QAction(self._icon(QStyle.SP_DialogOpenButton), "Import &CSV...", self)
        self.act_import_csv.setStatusTip("Import a CSV file into a new window")
        self.act_import_csv.triggered.connect(self.import_csv)

        self.act_import_jcamp = QAction(self._icon(QStyle.SP_FileDialogContentsView), "Import &JCAMP-DX...", self)
        self.act_import_jcamp.setShortcut(QKeySequence("Ctrl+J"))
        self.act_import_jcamp.setStatusTip("Import a JCAMP-DX spectra file (*.dx) into a new window")
        self.act_import_jcamp.triggered.connect(self.import_jcamp)

        self.act_import_winisi = QAction(self._icon(QStyle.SP_DriveHDIcon), "Import &WinISI...", self)
        self.act_import_winisi.setStatusTip("Import a WinISI file (*.nir, *.cal, *.chk, *.red, *.anl, *.eqa)")
        self.act_import_winisi.triggered.connect(self.import_winisi)

        self.act_import_excel = QAction(self._icon(QStyle.SP_FileDialogDetailedView), "Import &Excel...", self)
        self.act_import_excel.setStatusTip("Import an Excel workbook (*.xlsx) into a new window")
        self.act_import_excel.triggered.connect(self.import_excel)

        self.act_export_excel = QAction(self._icon(QStyle.SP_DialogSaveButton), "Export E&xcel...", self)
        self.act_export_excel.setShortcut(QKeySequence("Ctrl+E"))
        self.act_export_excel.setStatusTip("Save the active table as Excel workbook (*.xlsx)")
        self.act_export_excel.triggered.connect(self.export_excel)

        self.act_export_winisi = QAction(self._icon(QStyle.SP_DriveHDIcon), "Export &WinISI...", self)
        self.act_export_winisi.setStatusTip("Save the active table as WinISI file (*.cal, *.nir, *.chk)")
        self.act_export_winisi.triggered.connect(self.export_winisi)

        self.act_open_project = QAction(self._icon(QStyle.SP_DirOpenIcon), "&Open Project (*.xlsx)...", self)
        self.act_open_project.setShortcut(QKeySequence.Open)
        self.act_open_project.setStatusTip("Open a project: every sheet of the workbook becomes a table")
        self.act_open_project.triggered.connect(self.open_project)

        self.act_save_project = QAction(self._icon(QStyle.SP_DialogSaveButton), "&Save Project (*.xlsx)", self)
        self.act_save_project.setShortcut(QKeySequence.Save)
        self.act_save_project.setStatusTip("Save all open tables in the project workbook, one sheet per table")
        self.act_save_project.triggered.connect(self.save_project)

        self.act_save_project_as = QAction("Save Project &As (*.xlsx)...", self)
        self.act_save_project_as.setShortcut(QKeySequence.SaveAs)
        self.act_save_project_as.setStatusTip("Save all open tables in a new project workbook")
        self.act_save_project_as.triggered.connect(self.save_project_as)

        self.act_close_project = QAction("Close &Project", self)
        self.act_close_project.setStatusTip("Close all tables and start a new, empty project")
        self.act_close_project.triggered.connect(self.close_project)

        self.act_close = QAction(self._icon(QStyle.SP_DialogCloseButton), "&Close", self)
        self.act_close.setShortcut(QKeySequence("Ctrl+W"))
        self.act_close.setStatusTip("Close the active window")
        self.act_close.triggered.connect(self.mdi.closeActiveSubWindow)

        self.act_close_all = QAction("Close &All", self)
        self.act_close_all.setStatusTip("Close all windows")
        self.act_close_all.triggered.connect(self.mdi.closeAllSubWindows)

        self.act_exit = QAction("E&xit", self)
        self.act_exit.setShortcut(QKeySequence.Quit)
        self.act_exit.setStatusTip("Exit the application")
        self.act_exit.triggered.connect(self.close)

        # Window arrangement: three exclusive view modes. The active one is shown
        # pressed in the toolbar and checked in the Window menu. Clicking the active
        # mode again re-arranges the windows (e.g. after moving them by hand).
        self.act_cascade = QAction(cascade_icon(), "&Cascade", self, checkable=True)
        self.act_cascade.setStatusTip("Arrange the windows overlapping, one behind the other")
        self.act_tile = QAction(tile_icon(), "&Tile", self, checkable=True)
        self.act_tile.setStatusTip("Arrange the windows side by side")
        self.act_tabbed = QAction(tabbed_icon(), "Tab&bed View", self, checkable=True)
        self.act_tabbed.setStatusTip("Show the windows as tabs at the bottom")

        self.view_mode_group = QActionGroup(self)
        self.view_mode_group.setExclusive(True)
        self.view_mode_actions = {
            VIEW_CASCADE: self.act_cascade,
            VIEW_TILE: self.act_tile,
            VIEW_TABBED: self.act_tabbed,
        }
        for mode, action in self.view_mode_actions.items():
            self.view_mode_group.addAction(action)
            action.triggered.connect(lambda _=False, m=mode: self.set_view_mode(m))
        self.view_mode = VIEW_CASCADE
        self.act_cascade.setChecked(True)

        self.act_next = QAction("Ne&xt", self)
        self.act_next.setShortcut(QKeySequence.NextChild)
        self.act_next.setStatusTip("Activate the next window")
        self.act_next.triggered.connect(self.mdi.activateNextSubWindow)

        self.act_previous = QAction("Pre&vious", self)
        self.act_previous.setShortcut(QKeySequence.PreviousChild)
        self.act_previous.setStatusTip("Activate the previous window")
        self.act_previous.triggered.connect(self.mdi.activatePreviousSubWindow)

        # Edit > Select: rows (samples) are selected by clicking the row header.
        self.act_select_rowindex = QAction("By &Rowindex...", self)
        self.act_select_rowindex.setStatusTip("Select samples by their row numbers, e.g. 3,5,7-23")
        self.act_select_rowindex.triggered.connect(self.select_by_rowindex)
        self.act_select_sample_infos = QAction("By &Sample Infos...", self)
        self.act_select_sample_infos.setStatusTip(
            "Select samples by Sample ID or categorical values (wildcards * ? #) and/or a date range")
        self.act_select_sample_infos.triggered.connect(self.select_by_sample_infos)
        self.act_select_ith = QAction("&Ith Sample...", self)
        self.act_select_ith.setStatusTip("Select every i-th sample from a starting position")
        self.act_select_ith.triggered.connect(self.select_ith_sample)
        self.act_select_random = QAction("R&andom Samples...", self)
        self.act_select_random.setStatusTip("Select a number of samples at random")
        self.act_select_random.triggered.connect(self.select_random_samples)
        self.act_select_reverse = QAction("Re&verse", self)
        self.act_select_reverse.setStatusTip("Select the unselected samples and unselect the selected ones")
        self.act_select_reverse.triggered.connect(self.select_reverse)
        self.act_select_clear = QAction("&Clear", self)
        self.act_select_clear.setStatusTip("Unselect all samples")
        self.act_select_clear.triggered.connect(self.select_clear)
        # Edit > Undo / Redo: one undo history per table (the active table is used).
        self.undo_group = QUndoGroup(self)
        self.act_undo = self.undo_group.createUndoAction(self, "&Undo")
        self.act_undo.setShortcut(QKeySequence("Ctrl+Z"))
        self.act_undo.setStatusTip("Undo the last change of the active table")
        self.act_redo = self.undo_group.createRedoAction(self, "&Redo")
        self.act_redo.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.act_redo.setStatusTip("Redo the change undone last")

        # Edit > Ignore / Delete
        self.act_ignore_selected = QAction("&Ignore Selected Samples", self)
        self.act_ignore_selected.setStatusTip("Mark the selected samples as ignored: kept, but not used")
        self.act_ignore_selected.triggered.connect(self.ignore_selected)
        self.act_restore_ignored = QAction("&Restore Ignored Samples", self)
        self.act_restore_ignored.setStatusTip(
            "Use ignored samples again: the selected ones, or all if no ignored sample is selected")
        self.act_restore_ignored.triggered.connect(self.restore_ignored)
        self.act_ignored_to_new = QAction("&Write Ignored Samples to New Data Set", self)
        self.act_ignored_to_new.setStatusTip("Copy the ignored samples into a new table")
        self.act_ignored_to_new.triggered.connect(self.ignored_to_new_data_set)
        self.act_delete_ignored = QAction("&Delete (Purge) Ignored Samples...", self)
        self.act_delete_ignored.setStatusTip("Remove the ignored samples from the table")
        self.act_delete_ignored.triggered.connect(self.delete_ignored)
        self.act_delete_selected = QAction("Delete (&Purge) Selected Samples...", self)
        self.act_delete_selected.setStatusTip("Remove the selected samples from the table")
        self.act_delete_selected.triggered.connect(self.delete_selected)
        self._ignore_actions = [self.act_ignore_selected, self.act_restore_ignored, self.act_ignored_to_new,
                                self.act_delete_ignored, self.act_delete_selected]

        self.act_average = QAction("&Average...", self)
        self.act_average.setStatusTip("Average samples with the same number, or groups of samples, "
                                      "into a new data set")
        self.act_average.triggered.connect(self.average)
        self._ignore_actions.append(self.act_average)  # enabled when a table is open

        # Not implemented yet.
        self.act_merge = QAction("&Merge...", self)
        self.act_merge.setStatusTip("Add the samples of other data sets with the same range to the active one")
        self.act_merge.triggered.connect(self.merge)
        self._ignore_actions.append(self.act_merge)  # enabled when a table is open
        # Analysis
        self.act_prediction = QAction("&Prediction...", self)
        self.act_prediction.setStatusTip("Predict with a WinISI equation file (*.eqa): predicted value, "
                                         "Global H and Neighbourhood H of every equation as new columns")
        self.act_prediction.triggered.connect(self.prediction)
        self._ignore_actions.append(self.act_prediction)  # enabled when a table is open
        self.act_validation = QAction("&Validation...", self)
        self.act_validation.setStatusTip("Predict with a WinISI equation file and compare the predicted with the "
                                         "reference values: scatter plot and statistics")
        self.act_validation.triggered.connect(self.validation)
        self._ignore_actions.append(self.act_validation)
        self.act_import_reference = QAction("Import &Reference Values...", self)
        self._pending_actions = [self.act_import_reference]
        for action in self._pending_actions:
            action.setEnabled(False)
            action.setStatusTip("Not available yet")
        self._select_actions = [self.act_select_rowindex, self.act_select_sample_infos, self.act_select_ith,
                                self.act_select_random, self.act_select_reverse, self.act_select_clear]

        # Graphics
        self.act_spectra = QAction(spectra_icon(), "&Spectra", self)
        self.act_spectra.setStatusTip("Show the spectra of the active data set as lines in a new window")
        self.act_spectra.triggered.connect(self.show_spectra)
        self.act_histogram = QAction("&Histogram", self)
        self.act_xy_plot = QAction("&XY Plot", self)
        for action in (self.act_histogram, self.act_xy_plot):
            action.setEnabled(False)
            action.setStatusTip("Not available yet")
            self._pending_actions.append(action)

        self.act_preferences = QAction("&Preferences...", self)
        self.act_preferences.setMenuRole(QAction.PreferencesRole)
        self.act_preferences.setStatusTip("Settings: column order, spectra view and hidden columns of data sets")
        self.act_preferences.triggered.connect(self.preferences)

        self.act_about = QAction("&About", self)
        self.act_about.setStatusTip("Show information about the application")
        self.act_about.triggered.connect(self.about)

    def _create_menus(self) -> None:
        mb = self.menuBar()

        files_menu = mb.addMenu("&Files")
        files_menu.addAction(self.act_open_project)
        files_menu.addAction(self.act_save_project)
        files_menu.addAction(self.act_save_project_as)
        files_menu.addAction(self.act_close_project)
        files_menu.addSeparator()
        import_menu = files_menu.addMenu("&Import")
        import_menu.addAction(self.act_import_data)
        import_menu.addSeparator()
        import_menu.addAction(self.act_import_csv)
        import_menu.addAction(self.act_import_jcamp)
        import_menu.addAction(self.act_import_winisi)
        import_menu.addAction(self.act_import_excel)
        export_menu = files_menu.addMenu("&Export")
        export_menu.addAction(self.act_export_excel)
        export_menu.addAction(self.act_export_winisi)
        files_menu.addSeparator()
        files_menu.addAction(self.act_close)
        files_menu.addAction(self.act_close_all)
        files_menu.addSeparator()
        files_menu.addAction(self.act_exit)

        edit_menu = mb.addMenu("&Edit")
        edit_menu.addAction(self.act_undo)
        edit_menu.addAction(self.act_redo)
        edit_menu.addSeparator()
        select_menu = edit_menu.addMenu("&Select")
        select_menu.addAction(self.act_select_rowindex)
        select_menu.addAction(self.act_select_sample_infos)
        select_menu.addAction(self.act_select_ith)
        select_menu.addAction(self.act_select_random)
        select_menu.addSeparator()
        select_menu.addAction(self.act_select_reverse)
        select_menu.addAction(self.act_select_clear)
        ignore_menu = edit_menu.addMenu("&Ignore / Delete")
        ignore_menu.addAction(self.act_ignore_selected)
        ignore_menu.addAction(self.act_restore_ignored)
        ignore_menu.addAction(self.act_ignored_to_new)
        ignore_menu.addSeparator()
        ignore_menu.addAction(self.act_delete_ignored)
        ignore_menu.addAction(self.act_delete_selected)
        edit_menu.addAction(self.act_average)
        edit_menu.addAction(self.act_merge)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_import_reference)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_preferences)

        graphics_menu = mb.addMenu("&Graphics")
        graphics_menu.addAction(self.act_spectra)
        graphics_menu.addAction(self.act_histogram)
        graphics_menu.addAction(self.act_xy_plot)

        analysis_menu = mb.addMenu("&Analysis")
        analysis_menu.addAction(self.act_prediction)
        analysis_menu.addAction(self.act_validation)

        self.view_menu = mb.addMenu("&View")  # filled after docks/toolbar exist

        self.window_menu = mb.addMenu("&Window")
        self.window_menu.aboutToShow.connect(self._update_window_menu)

        help_menu = mb.addMenu("&Help")
        help_menu.addAction(self.act_about)

    def _create_toolbar(self) -> None:
        self.toolbar = QToolBar("Main Toolbar", self)
        self.toolbar.setObjectName("MainToolbar")
        self.toolbar.addAction(self.act_open_project)
        self.toolbar.addAction(self.act_save_project)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.act_import_data)
        self.toolbar.addAction(self.act_close)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.act_spectra)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.act_cascade)
        self.toolbar.addAction(self.act_tile)
        self.toolbar.addAction(self.act_tabbed)
        self.addToolBar(Qt.TopToolBarArea, self.toolbar)

    def _create_docks(self) -> None:
        # Left: list of open data sets
        self.dataset_list = QListWidget()
        self.dataset_list.itemActivated.connect(self._on_dataset_activated)
        self.dataset_list.itemClicked.connect(self._on_dataset_activated)
        self.dock_datasets = QDockWidget("Data Sets", self)
        self.dock_datasets.setObjectName("DockDataSets")
        self.dock_datasets.setWidget(self.dataset_list)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.dock_datasets)

        # Left, below the data sets: math treatments of the plotted spectra
        self.math_panel = MathTreatmentsPanel()
        self.math_panel.changed.connect(self._on_math_treatments_changed)
        self.dock_math = QDockWidget("Math Treatments", self)
        self.dock_math.setObjectName("DockMathTreatments")
        self.dock_math.setWidget(self.math_panel)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.dock_math)
        self.splitDockWidget(self.dock_datasets, self.dock_math, Qt.Vertical)

        # Right: properties of the active data set
        self.properties_panel = PropertiesPanel()
        self.dock_properties = QDockWidget("Properties", self)
        self.dock_properties.setObjectName("DockProperties")
        self.dock_properties.setWidget(self.properties_panel)
        self.addDockWidget(Qt.RightDockWidgetArea, self.dock_properties)

        # Right, as a tab next to Properties: settings of the active spectra window
        self.spectra_panel = SpectraSettingsPanel()
        self.dock_spectra = QDockWidget("Spectra Settings", self)
        self.dock_spectra.setObjectName("DockSpectraSettings")
        self.dock_spectra.setWidget(self.spectra_panel)
        self.addDockWidget(Qt.RightDockWidgetArea, self.dock_spectra)
        self.tabifyDockWidget(self.dock_properties, self.dock_spectra)
        self.dock_spectra.hide()

        # Right, as a tab next to Properties: settings of the active validation window
        self.validation_panel = ValidationSettingsPanel()
        self.dock_validation = QDockWidget("Validation Settings", self)
        self.dock_validation.setObjectName("DockValidationSettings")
        self.dock_validation.setWidget(self.validation_panel)
        self.addDockWidget(Qt.RightDockWidgetArea, self.dock_validation)
        self.tabifyDockWidget(self.dock_properties, self.dock_validation)
        self.dock_validation.hide()

        self.view_menu.addAction(self.toolbar.toggleViewAction())
        self.view_menu.addAction(self.dock_datasets.toggleViewAction())
        self.view_menu.addAction(self.dock_math.toggleViewAction())
        self.view_menu.addAction(self.dock_properties.toggleViewAction())
        self.view_menu.addAction(self.dock_spectra.toggleViewAction())
        self.view_menu.addAction(self.dock_validation.toggleViewAction())
        self.act_statusbar = QAction("&Status Bar", self, checkable=True, checked=True)
        self.act_statusbar.toggled.connect(lambda on: self.statusBar().setVisible(on))
        self.view_menu.addAction(self.act_statusbar)

    def _create_statusbar(self) -> None:
        self.status_info = QLabel()
        self.statusBar().addPermanentWidget(self.status_info)
        self.statusBar().showMessage("Ready")

    # --------------------------------------------------------------- settings
    def _restore_settings(self) -> None:
        geometry = self.settings.value("window/geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        state = self.settings.value("window/state")
        if state is not None:
            self.restoreState(state)
        self.dock_spectra.hide()  # shown again with the first spectra window
        self.dock_validation.hide()  # shown again with the first validation window
        mode = self.settings.value("window/view_mode", "")
        if mode not in self.view_mode_actions:  # setting of older versions
            mode = VIEW_TABBED if self.settings.value("window/tabbed", False, type=bool) else VIEW_CASCADE
        self.set_view_mode(mode)

    def closeEvent(self, event) -> None:
        if not self._confirm_discard("Exit"):
            event.ignore()
            return
        self.settings.setValue("window/geometry", self.saveGeometry())
        self.settings.setValue("window/state", self.saveState())
        self.settings.setValue("window/view_mode", self.view_mode)
        super().closeEvent(event)

    # ---------------------------------------------------------------- actions
    def import_data_set(self) -> None:
        """One import for every supported format; the reader is chosen by the file extension."""
        groups = [
            ("CSV Files", ("csv", "txt"), lambda path: [read_csv_file(path)]),
            ("JCAMP-DX Files", ("dx", "jdx", "jcamp"), read_jcamp_file),
            ("WinISI Files", ("nir", "cal", "chk", "red", "anl"), read_winisi_file),
            ("WinISI Equation Files", ("eqa",), read_eqa_file),
            ("Excel Workbooks", ("xlsx",), read_excel_file),
        ]
        readers = {f".{ext}": reader for _, exts, reader in groups for ext in exts}

        # Upper case variants too: file dialogs on Linux/macOS match case-sensitively.
        def patterns(exts):
            return " ".join(f"*.{e} *.{e.upper()}" for e in exts)
        all_exts = [ext for _, exts, _ in groups for ext in exts]
        file_filter = ";;".join([f"All Data Sets ({patterns(all_exts)})"]
                                + [f"{name} ({patterns(exts)})" for name, exts, _ in groups]
                                + ["All Files (*)"])

        def read_any(path: Path):
            reader = readers.get(path.suffix.lower())
            if reader is None:
                raise ValueError(f"Unknown file type '{path.suffix}'. Supported: "
                                 + ", ".join(f"*.{e}" for e in all_exts))
            return reader(path)

        self._import_file("Import Data Set", "paths/last_import_dir", file_filter, read_any)

    def import_csv(self) -> None:
        self._import_file(
            "Import CSV",
            "paths/last_csv_dir",
            "CSV Files (*.csv);;Text Files (*.txt);;All Files (*)",
            lambda path: [read_csv_file(path)],
        )

    def import_jcamp(self) -> None:
        self._import_file(
            "Import JCAMP-DX",
            "paths/last_jcamp_dir",
            "JCAMP-DX Files (*.dx *.jdx *.jcamp);;All Files (*)",
            read_jcamp_file,
        )

    def import_winisi(self) -> None:
        # Upper case variants too: file dialogs on Linux/macOS match case-sensitively.
        def patterns(exts):
            return " ".join(f"*.{e} *.{e.upper()}" for e in exts)
        spectra = ("nir", "cal", "chk", "red")
        self._import_file(
            "Import WinISI",
            "paths/last_winisi_dir",
            f"WinISI Files ({patterns(spectra + ('anl', 'eqa'))});;"
            f"WinISI Spectra Files ({patterns(spectra)});;"
            f"WinISI Predicted Value Files ({patterns(('anl',))});;"
            f"WinISI Equation Files ({patterns(('eqa',))});;All Files (*)",
            lambda path: (read_eqa_file(path) if path.suffix.lower() == ".eqa"
                          else read_winisi_file(path)),
        )

    def import_excel(self) -> None:
        self._import_file(
            "Import Excel",
            "paths/last_excel_dir",
            "Excel Workbooks (*.xlsx *.XLSX);;All Files (*)",
            read_excel_file,
        )

    def export_excel(self) -> None:
        win = self._current_data_window()
        if win is None:
            return
        layout = None
        axis = win.spectral_axis()
        if axis is not None:
            dialog = ExcelExportDialog(axis.points, win.df.shape[1], self)
            if not dialog.exec():  # cancelled
                self.statusBar().showMessage("Export cancelled", 3000)
                return
            layout = dialog.layout_choice

        start_dir = Path(self.settings.value("paths/last_excel_dir", str(win.source_path.parent)))
        stem = Path(win.windowTitle()).stem
        file_name, _ = QFileDialog.getSaveFileName(
            self, "Export Excel", str(start_dir / f"{stem}.xlsx"), "Excel Workbooks (*.xlsx)")
        if not file_name:
            self.statusBar().showMessage("Export cancelled", 3000)
            return
        path = Path(file_name)
        if path.suffix.lower() != ".xlsx":
            path = path.with_name(path.name + ".xlsx")
        self.settings.setValue("paths/last_excel_dir", str(path.parent))

        self.statusBar().showMessage(f"Writing {path.name}...")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            write_excel(path, win, layout) if layout else write_excel(path, win)
        except Exception as exc:  # e.g. file open in Excel, disk full
            QApplication.restoreOverrideCursor()
            self.statusBar().showMessage("Export failed", 5000)
            QMessageBox.critical(self, "Export Excel", f"Could not write the file:\n{path}\n\n{exc}")
            return
        QApplication.restoreOverrideCursor()
        self.statusBar().showMessage(f"Exported {win.windowTitle()} to {path.name}", 5000)

    # --------------------------------------------------------------- projects
    def _data_windows(self) -> list[DataWindow]:
        return [sub.widget() for sub in self.mdi.subWindowList(QMdiArea.CreationOrder)
                if isinstance(sub.widget(), DataWindow)]

    def _update_title(self) -> None:
        name = self.project_path.name if self.project_path else "Untitled Project"
        self.setWindowTitle(f"{name} - {APP_NAME}")

    def _confirm_discard(self, title: str) -> bool:
        """Before the open tables are closed: offer to save them. False = cancelled."""
        if not self._data_windows():
            return True
        answer = QMessageBox.question(
            self, title, "Save the open tables in the project before they are closed?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Cancel:
            return False
        if answer == QMessageBox.Save:
            return self.save_project()
        return True

    def _close_all_windows(self) -> None:
        for sub in self.mdi.subWindowList():
            sub.close()
        # Delete them now, so the new tables are not listed together with the old ones.
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        QApplication.processEvents()

    def close_project(self) -> bool:
        if not self._confirm_discard("Close Project"):
            return False
        self._close_all_windows()
        self.project_path = None
        self.project_layout = LAYOUT_COLLAPSED
        self._update_title()
        self.statusBar().showMessage("New project", 3000)
        return True

    def open_project(self) -> None:
        start_dir = self.settings.value("paths/last_project_dir", str(Path.cwd()))
        file_name, _ = QFileDialog.getOpenFileName(
            self, "Open Project", start_dir, "Excel Workbooks (*.xlsx *.XLSX);;All Files (*)")
        if not file_name:
            self.statusBar().showMessage("Open cancelled", 3000)
            return
        if not self._confirm_discard("Open Project"):
            return
        self.load_project(Path(file_name))

    def load_project(self, path: Path) -> bool:
        self.settings.setValue("paths/last_project_dir", str(path.parent))
        self.statusBar().showMessage(f"Reading {path.name}...")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            frames = read_excel_file(path)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            self.statusBar().showMessage("Open failed", 5000)
            QMessageBox.critical(self, "Open Project", f"Could not read the file:\n{path}\n\n{exc}")
            return False
        self._close_all_windows()
        for df in frames:
            self.add_data_window(df, path)
        QApplication.restoreOverrideCursor()
        self.project_path = path
        self._update_title()
        self.statusBar().showMessage(f"Opened project {path.name}: {len(frames)} tables", 5000)
        return True

    def save_project(self) -> bool:
        if self.project_path is None:
            return self.save_project_as()
        return self._write_project(self.project_path)

    def save_project_as(self) -> bool:
        windows = self._data_windows()
        if not windows:
            QMessageBox.information(self, "Save Project", "There are no tables to save.")
            return False
        axes = [w.spectral_axis() for w in windows]
        if any(axes):
            dialog = ExcelExportDialog(max(a.points for a in axes if a), max(w.df.shape[1] for w in windows),
                                       self, "Save Project", self.project_layout, project=True)
            if not dialog.exec():
                self.statusBar().showMessage("Save cancelled", 3000)
                return False
            self.project_layout = dialog.layout_choice
        if self.project_path is not None:
            suggestion = self.project_path
        else:
            start_dir = Path(self.settings.value("paths/last_project_dir", str(windows[0].source_path.parent)))
            suggestion = start_dir / "Project.xlsx"
        file_name, _ = QFileDialog.getSaveFileName(
            self, "Save Project As", str(suggestion), "Excel Workbooks (*.xlsx)")
        if not file_name:
            self.statusBar().showMessage("Save cancelled", 3000)
            return False
        path = Path(file_name)
        if path.suffix.lower() != ".xlsx":
            path = path.with_name(path.name + ".xlsx")
        self.settings.setValue("paths/last_project_dir", str(path.parent))
        if not self._write_project(path):
            return False
        self.project_path = path
        self._update_title()
        return True

    def _write_project(self, path: Path) -> bool:
        windows = self._data_windows()
        if not windows:
            QMessageBox.information(self, "Save Project", "There are no tables to save.")
            return False
        self.statusBar().showMessage(f"Writing {path.name}...")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            write_workbook(path, windows, self.project_layout)
        except Exception as exc:  # e.g. file open in Excel, disk full
            QApplication.restoreOverrideCursor()
            self.statusBar().showMessage("Save failed", 5000)
            QMessageBox.critical(self, "Save Project", f"Could not write the file:\n{path}\n\n{exc}")
            return False
        QApplication.restoreOverrideCursor()
        self.statusBar().showMessage(f"Saved {len(windows)} tables in {path.name}", 5000)
        return True

    def export_winisi(self) -> None:
        win = self._current_data_window()
        if win is None:
            return
        if not win.has_spectra():
            QMessageBox.information(self, "Export WinISI",
                                    "The table has no spectra. WinISI files need spectra.")
            return
        filters = {
            ".cal": "WinISI Spectra and Lab Values (*.cal)",
            ".nir": "WinISI Spectra File (*.nir)",
            ".chk": "WinISI Spectra and Predicted Values (*.chk)",
        }
        ext = default_extension(win)
        start_dir = Path(self.settings.value("paths/last_winisi_export_dir", str(win.source_path.parent)))
        stem = Path(win.windowTitle()).stem
        file_name, chosen = QFileDialog.getSaveFileName(
            self, "Export WinISI", str(start_dir / f"{stem}{ext}"), ";;".join(filters.values()), filters[ext])
        if not file_name:
            self.statusBar().showMessage("Export cancelled", 3000)
            return
        path = Path(file_name)
        if path.suffix.lower() not in filters:
            wanted = next((e for e, f in filters.items() if f == chosen), ext)
            path = path.with_name(path.name + wanted)
        self.settings.setValue("paths/last_winisi_export_dir", str(path.parent))

        as_received = stored_as_received(win)
        if path.suffix.lower() == ".cal" and as_received is None:
            answer = QMessageBox.question(
                self, "Export WinISI", "Are the lab values on an as received moisture basis?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Yes)
            if answer == QMessageBox.Cancel:
                self.statusBar().showMessage("Export cancelled", 3000)
                return
            as_received = answer == QMessageBox.Yes

        self.statusBar().showMessage(f"Writing {path.name}...")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            warnings = write_winisi(path, win, as_received)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            self.statusBar().showMessage("Export failed", 5000)
            QMessageBox.critical(self, "Export WinISI", f"Could not write the file:\n{path}\n\n{exc}")
            return
        QApplication.restoreOverrideCursor()
        self.statusBar().showMessage(f"Exported {win.windowTitle()} to {path.name}", 5000)
        if warnings:
            QMessageBox.warning(self, "Export WinISI", f"{path.name} was written. Please note:\n\n"
                                + "\n".join(f"• {w}" for w in warnings))

    def _import_file(self, title: str, dir_key: str, file_filter: str, reader) -> None:
        """Ask for a file, read it with reader(path) -> list of DataFrames, show each one."""
        start_dir = self.settings.value(dir_key, str(Path.cwd()))
        file_name, _ = QFileDialog.getOpenFileName(self, title, start_dir, file_filter)
        if not file_name:
            self.statusBar().showMessage("Import cancelled", 3000)
            return

        path = Path(file_name)
        self.settings.setValue(dir_key, str(path.parent))
        self.statusBar().showMessage(f"Reading {path.name}...")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            frames = reader(path)
        except Exception as exc:  # show any parsing problem to the user
            QApplication.restoreOverrideCursor()
            self.statusBar().showMessage("Import failed", 5000)
            QMessageBox.critical(self, title, f"Could not read the file:\n{path}\n\n{exc}")
            return
        QApplication.restoreOverrideCursor()

        for number, df in enumerate(frames, start=1):
            # A JCAMP file with spectra of different X axes gives several tables.
            name = path.name if len(frames) == 1 else f"{path.name} ({number})"
            if TITLE_ATTR in df.attrs:  # e.g. sheets of an Excel file
                name = None
            self.add_data_window(df, path, name)
        rows = sum(len(df) for df in frames)
        self.statusBar().showMessage(f"Imported {path.name}: {rows} rows", 5000)

    def add_data_window(self, df: pd.DataFrame, path: Path, title: str | None = None) -> QMdiSubWindow:
        widget = DataWindow(df, path, title)
        self.undo_group.addStack(widget.undo_stack)
        widget.data_reset.connect(
            lambda w=widget: self.status_info.setText(w.summary()) if w is self._active_data_window() else None
        )
        widget.columns_deleted.connect(
            lambda w=widget: self.status_info.setText(w.summary()) if w is self._active_data_window() else None
        )
        # Spectra windows that show this data set are redrawn when it changes.
        for signal in (widget.data_reset, widget.columns_deleted, widget.column_types_changed,
                       widget.values_changed):
            signal.connect(lambda w=widget: self._on_data_set_changed(w))
        # Samples selected in the table are highlighted in the spectra windows.
        widget.table.selectionModel().selectionChanged.connect(
            lambda *_args, w=widget: self._on_data_set_selection_changed(w))
        sub = self.mdi.addSubWindow(widget)
        sub.setAttribute(Qt.WA_DeleteOnClose)
        sub.setWindowIcon(table_icon())
        # Refresh after the event loop has fully removed the closed window.
        sub.destroyed.connect(lambda: QTimer.singleShot(0, self._refresh_dataset_list))
        sub.resize(700, 450)
        sub.show()
        self._refresh_dataset_list()
        # Keep the chosen arrangement when a new window arrives.
        if self.view_mode != VIEW_TABBED:
            self.set_view_mode(self.view_mode)
        return sub

    # --------------------------------------------------------------- graphics
    def _spectra_windows(self) -> list[SpectraPlotWindow]:
        return [sub.widget() for sub in self.mdi.subWindowList(QMdiArea.CreationOrder)
                if isinstance(sub.widget(), SpectraPlotWindow)]

    def _spectra_data_sets(self) -> list[DataWindow]:
        return [w for w in self._data_windows() if w.has_spectra()]

    def show_spectra(self) -> None:
        """Graphics > Spectra: new window with the spectra of the active data set."""
        available = self._spectra_data_sets()
        if not available:
            QMessageBox.information(self, "Spectra", "No open data set has spectra.")
            return
        current = self._current_data_window()
        start = current if current is not None and any(current is w for w in available) else available[0]
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            widget = SpectraPlotWindow([start], self.math_panel.active_steps())
        finally:
            QApplication.restoreOverrideCursor()
        widget.status_message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        sub = self.mdi.addSubWindow(widget)
        sub.setAttribute(Qt.WA_DeleteOnClose)
        sub.setWindowIcon(self.act_spectra.icon())
        sub.destroyed.connect(lambda: QTimer.singleShot(0, self._after_spectra_window_closed))
        sub.resize(750, 480)
        self.spectra_panel.set_available_datasets(available)
        sub.show()
        self.mdi.setActiveSubWindow(sub)
        if self.view_mode != VIEW_TABBED:
            self.set_view_mode(self.view_mode)
            self.mdi.setActiveSubWindow(sub)
        self._show_spectra_settings(widget)

    def _on_math_treatments_changed(self) -> None:
        steps = self.math_panel.active_steps()
        windows = self._spectra_windows()
        if not windows:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for plot in windows:
                plot.set_treatments(steps)
        finally:
            QApplication.restoreOverrideCursor()

    def _show_spectra_settings(self, widget: SpectraPlotWindow) -> None:
        self.spectra_panel.set_window(widget)
        self.dock_spectra.show()
        self.dock_spectra.raise_()

    def _after_spectra_window_closed(self) -> None:
        if not self._spectra_windows():
            self.spectra_panel.set_window(None)
            self.dock_spectra.hide()
            self.dock_properties.raise_()

    def _on_data_set_selection_changed(self, win: DataWindow) -> None:
        for plot in self._spectra_windows():
            if any(win is w for w in plot.datasets):
                plot.update_selection()
        for val in self._validation_windows():
            if val.data is win:
                val.update_selection()

    def _on_data_set_changed(self, win: DataWindow) -> None:
        for plot in self._spectra_windows():
            plot.data_changed(win)
        for val in self._validation_windows():
            if val.data is win:
                val.data_changed()
        self._update_actions()

    def set_view_mode(self, mode: str) -> None:
        """Switch to cascade, tile or tabbed view and mark the mode as selected."""
        self.view_mode = mode
        self.view_mode_actions[mode].setChecked(True)
        if mode == VIEW_TABBED:
            self.mdi.setViewMode(QMdiArea.TabbedView)
        else:
            self.mdi.setViewMode(QMdiArea.SubWindowView)
            if mode == VIEW_TILE:
                self.mdi.tileSubWindows()
            else:
                self.mdi.cascadeSubWindows()
        self._update_actions()

    def preferences(self) -> None:
        dialog = PreferencesDialog(self)
        dialog.applied.connect(self._apply_preferences)
        dialog.exec()

    def _apply_preferences(self, prefs) -> None:
        """Apply or OK in Preferences: display formats change at once in every table."""
        formats = prefs.column_formats()
        for win in self._data_windows():
            win.model.set_formats(formats)
        self.statusBar().showMessage("Preferences saved", 5000)

    def about(self) -> None:
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME}</b><p>Import and view CSV, JCAMP-DX, WinISI and Excel spectra data; export to Excel and WinISI.</p>"
            "<p>Built with Python, PySide6 and pandas.</p>",
        )

    # ------------------------------------------------------------ selection
    def select_by_rowindex(self) -> None:
        win = self._current_data_window()
        if win is None or win.model.rowCount() == 0:
            return
        dialog = SelectByRowIndexDialog(win.model.rowCount(), self)
        if dialog.exec() != SelectByRowIndexDialog.Accepted:
            return
        win.select_rows(dialog.rows, add=dialog.add_to_selection)
        self._show_selection_status(win)

    def select_by_sample_infos(self) -> None:
        win = self._current_data_window()
        if win is None or win.model.rowCount() == 0:
            return
        dialog = SelectBySampleInfosDialog(win, self)
        if dialog.exec() != SelectBySampleInfosDialog.Accepted:
            return
        win.select_rows(dialog.rows, add=dialog.add_to_selection)
        self._show_selection_status(win)

    def select_ith_sample(self) -> None:
        win = self._current_data_window()
        if win is None or win.model.rowCount() == 0:
            return
        dialog = SelectIthSampleDialog(win.model.rowCount(), self)
        if dialog.exec() == SelectIthSampleDialog.Accepted:
            win.select_rows(dialog.rows, add=dialog.add_to_selection)
            self._show_selection_status(win)

    def select_random_samples(self) -> None:
        win = self._current_data_window()
        if win is None or win.model.rowCount() == 0:
            return
        dialog = SelectRandomSamplesDialog(win.model.rowCount(), self)
        if dialog.exec() == SelectRandomSamplesDialog.Accepted:
            win.select_rows(dialog.rows, add=dialog.add_to_selection)
            self._show_selection_status(win)

    # ---------------------------------------------------------- ignore/delete
    def ignore_selected(self) -> None:
        win = self._current_data_window()
        if win is None:
            return
        rows = win.selected_rows()
        if not rows:
            self._no_selection("Ignore Selected Samples")
            return
        count = win.ignore_rows(rows)
        self.statusBar().showMessage(
            f"{count} sample(s) ignored" if count else "The selected samples are already ignored", 5000)

    def restore_ignored(self) -> None:
        win = self._current_data_window()
        if win is None:
            return
        ignored = set(win.ignored_rows())
        selected = [r for r in win.selected_rows() if r in ignored]
        count = win.restore_rows(selected or None)
        self.statusBar().showMessage(f"{count} ignored sample(s) restored" if count
                                     else "There are no ignored samples", 5000)

    def ignored_to_new_data_set(self) -> None:
        win = self._current_data_window()
        if win is None:
            return
        rows = win.ignored_rows()
        if not rows:
            QMessageBox.information(self, "Write Ignored Samples to New Data Set",
                                    "The table has no ignored samples.")
            return
        df = win.df.iloc[rows].reset_index(drop=True)
        title = f"{Path(win.windowTitle()).stem} - Ignored"
        self._add_derived_data_set(win, df, rows, title)
        self.statusBar().showMessage(f"{len(rows)} ignored sample(s) written to '{title}'", 5000)

    def average(self) -> None:
        win = self._current_data_window()
        if win is None or win.model.rowCount() == 0:
            return
        dialog = AverageDialog(win, self)
        if dialog.exec() != AverageDialog.Accepted:
            return
        groups = dialog.groups()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            df = average_groups(win.df, win.column_types, groups)
            self._add_derived_data_set(win, df, [g[0] for g in groups], dialog.name)
        finally:
            QApplication.restoreOverrideCursor()
        self.statusBar().showMessage(
            f"{len(dialog.rows())} samples averaged to {len(groups)} in '{dialog.name}'", 5000)

    def prediction(self) -> None:
        """Analysis > Prediction (like the WinISI program MONITOR)."""
        self._predict_with_dialog("Prediction")

    def validation(self) -> None:
        """Analysis > Validation: prediction, then predicted against reference values in a new window."""
        done = self._predict_with_dialog("Validation")
        if done is None:
            return
        win, path, eqa = done
        equations = [EquationInfo(eq.name, eq.sec) for eq in eqa.equations]
        widget = ValidationWindow(win, equations, path.name)
        widget.status_message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        sub = self.mdi.addSubWindow(widget)
        sub.setAttribute(Qt.WA_DeleteOnClose)
        sub.destroyed.connect(lambda: QTimer.singleShot(0, self._after_validation_window_closed))
        sub.resize(1000, 520)
        sub.show()
        self.mdi.setActiveSubWindow(sub)
        if self.view_mode != VIEW_TABBED:
            self.set_view_mode(self.view_mode)
            self.mdi.setActiveSubWindow(sub)
        self._show_validation_settings(widget)

    def _predict_with_dialog(self, title: str):
        """Ask for equation file and data set, add the prediction columns. -> (window, path, eqa) or None."""
        windows = self._data_windows()
        if not windows:
            return None
        dialog = PredictionDialog(windows, self._current_data_window(), self, title)
        if dialog.exec() != PredictionDialog.Accepted:
            return None
        win, path = dialog.window, dialog.eqa_path
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            eqa = read_equations(path)
            results, notes = run_prediction(win, path)
            add_prediction_columns(win, results, path.name)
        except Exception as exc:  # file or wavelength problems are shown to the user
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, title, f"Prediction with {path.name} failed:\n\n{exc}")
            return None
        QApplication.restoreOverrideCursor()
        sub = win.parentWidget()
        if isinstance(sub, QMdiSubWindow):
            self.mdi.setActiveSubWindow(sub)
        self.statusBar().showMessage(
            f"{len(results)} equation(s) of {path.name} predicted for {win.model.rowCount()} samples "
            f"of '{win.windowTitle()}'", 5000)
        if notes:
            QMessageBox.information(self, title, "\n\n".join(notes))
        return win, path, eqa

    def _validation_windows(self) -> list[ValidationWindow]:
        return [sub.widget() for sub in self.mdi.subWindowList(QMdiArea.CreationOrder)
                if isinstance(sub.widget(), ValidationWindow)]

    def _show_validation_settings(self, widget: ValidationWindow) -> None:
        self.validation_panel.set_window(widget)
        self.dock_validation.show()
        self.dock_validation.raise_()

    def _after_validation_window_closed(self) -> None:
        if not self._validation_windows():
            self.validation_panel.set_window(None)
            self.dock_validation.hide()
            self.dock_properties.raise_()

    def merge(self) -> None:
        win = self._current_data_window()
        if win is None:
            return
        dialog = MergeDialog(win, self._data_windows(), self)
        if not dialog.candidates:
            QMessageBox.information(self, "Merge",
                                    f"No other open data set has the same range as '{win.windowTitle()}'.")
            return
        if dialog.exec() != MergeDialog.Accepted:
            return
        sources = dialog.sources()
        at_start = dialog.at_start.isChecked()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            df, types, hidden, raw = merge_tables(win, sources, at_start)
            names = ", ".join(f"'{s.window.windowTitle()}'" for s in sources)
            added = df.shape[0] - win.model.rowCount()
            win.replace_table(df, types, hidden, raw, f"Merge {names}")
        finally:
            QApplication.restoreOverrideCursor()
        self.statusBar().showMessage(f"{added} sample(s) of {names} merged into '{win.windowTitle()}'", 5000)

    def _add_derived_data_set(self, win: DataWindow, df: pd.DataFrame, source_rows: list[int],
                              title: str) -> None:
        """New table made from the rows of another one (e.g. ignored or averaged samples)."""
        # In the new table the samples are used: clear their Ignored flags.
        for col, col_type in enumerate(win.column_types):
            if col_type == ColumnType.IGNORED and win.model.is_bool_column(col):
                df.iloc[:, col] = False
        # Keep groups, hidden columns, spectra view, header and WinISI bytes of the table.
        attrs = dict(win.source_attrs)
        attrs.pop(TITLE_ATTR, None)
        attrs[FILE_HEADER_ATTR] = dict(win.file_header)
        attrs[COLUMN_GROUPS_ATTR] = {str(name): t.name for name, t in zip(df.columns, win.column_types)
                                     if t not in (ColumnType.SAMPLE_ID, ColumnType.SPECTRA)}
        attrs[IGNORED_COLUMNS_ATTR] = [name for name, t in zip(df.columns, win.column_types)
                                       if t == ColumnType.IGNORED]
        attrs[HIDDEN_COLUMNS_ATTR] = [name for i, name in enumerate(df.columns) if win.is_column_hidden(i)]
        attrs[SPECTRA_VIEW_ATTR] = win.spectra_view
        raw = win.raw_for_rows(source_rows)
        if raw is None:
            attrs.pop(WINISI_RAW_ATTR, None)
        else:
            attrs[WINISI_RAW_ATTR] = raw
        df.attrs = attrs
        self.add_data_window(df, win.source_path, title)

    def delete_ignored(self) -> None:
        win = self._current_data_window()
        if win is None:
            return
        rows = win.ignored_rows()
        if not rows:
            QMessageBox.information(self, "Delete (Purge) Ignored Samples", "The table has no ignored samples.")
            return
        if self._confirm_delete(win, "Delete (Purge) Ignored Samples", len(rows), "ignored"):
            win.delete_rows(rows, f"Delete (Purge) {len(rows)} Ignored Sample(s)")
            self.statusBar().showMessage(f"{len(rows)} ignored sample(s) deleted", 5000)

    def delete_selected(self) -> None:
        win = self._current_data_window()
        if win is None:
            return
        rows = win.selected_rows()
        if not rows:
            self._no_selection("Delete (Purge) Selected Samples")
            return
        if self._confirm_delete(win, "Delete (Purge) Selected Samples", len(rows), "selected"):
            win.delete_rows(rows, f"Delete (Purge) {len(rows)} Selected Sample(s)")
            self.statusBar().showMessage(f"{len(rows)} selected sample(s) deleted", 5000)

    def _confirm_delete(self, win, title: str, count: int, kind: str) -> bool:
        answer = QMessageBox.question(
            self, title,
            f"Delete {count} {kind} sample(s) of {win.model.rowCount()} from '{win.windowTitle()}'?\n\n"
            "The samples are removed from the table. You can undo this with Edit > Undo (Ctrl+Z).",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    def _no_selection(self, title: str) -> None:
        QMessageBox.information(self, title, "No samples are selected.\n\n"
                                "Select samples by clicking the row headers or with Edit > Select.")

    def select_reverse(self) -> None:
        win = self._current_data_window()
        if win is not None:
            win.reverse_row_selection()
            self._show_selection_status(win)

    def select_clear(self) -> None:
        win = self._current_data_window()
        if win is not None:
            win.clear_row_selection()
            self._show_selection_status(win)

    def _show_selection_status(self, win: DataWindow) -> None:
        self.statusBar().showMessage(f"{len(win.selected_rows())} of {win.model.rowCount()} samples selected", 5000)

    # --------------------------------------------------------- state updates
    def _active_data_window(self) -> DataWindow | None:
        sub = self.mdi.activeSubWindow()
        return sub.widget() if sub and isinstance(sub.widget(), DataWindow) else None

    def _current_data_window(self) -> DataWindow | None:
        """Active window, or the one shown in Properties (activation is lost when a dock has focus)."""
        return self._active_data_window() or self.properties_panel._window

    def _update_actions(self) -> None:
        has_windows = bool(self.mdi.subWindowList())
        self.act_close.setEnabled(has_windows)
        self.act_save_project.setEnabled(has_windows)
        self.act_save_project_as.setEnabled(has_windows)
        self.act_export_excel.setEnabled(has_windows)
        self.act_export_winisi.setEnabled(has_windows)
        self.act_close_all.setEnabled(has_windows)
        self.act_next.setEnabled(has_windows)
        self.act_previous.setEnabled(has_windows)
        for action in self._select_actions + self._ignore_actions:
            action.setEnabled(has_windows)
        self.act_spectra.setEnabled(any(w.has_spectra() for w in self._data_windows()))

    def _on_subwindow_activated(self, sub: QMdiSubWindow | None) -> None:
        self._update_actions()
        if sub is not None and isinstance(sub.widget(), SpectraPlotWindow):
            self._show_spectra_settings(sub.widget())
            return
        if sub is not None and isinstance(sub.widget(), ValidationWindow):
            self._show_validation_settings(sub.widget())
            return
        win = self._active_data_window()
        if win is not None and (self.dock_spectra.isVisible() or self.dock_validation.isVisible()):
            self.dock_properties.raise_()
        if win is None:
            # In windowed view, activation is lost when the user clicks into a dock.
            # Keep showing the last window then; clear only when no window is left.
            if not self.mdi.subWindowList():
                self.status_info.setText("")
                self.properties_panel.set_window(None)
            return
        self.status_info.setText(win.summary())
        self.undo_group.setActiveStack(win.undo_stack)
        self.properties_panel.set_window(win)
        for i in range(self.dataset_list.count()):
            item = self.dataset_list.item(i)
            if item.data(Qt.UserRole) is sub:
                self.dataset_list.setCurrentItem(item)
                break

    def _refresh_dataset_list(self) -> None:
        if not self.mdi.subWindowList():
            self.status_info.setText("")
            self.properties_panel.set_window(None)
        self.dataset_list.clear()
        active = self.mdi.activeSubWindow()
        for sub in self.mdi.subWindowList():
            widget = sub.widget()
            if not isinstance(widget, DataWindow):
                continue
            item = QListWidgetItem(sub.windowIcon(), widget.windowTitle())
            item.setToolTip(str(widget.source_path))
            item.setData(Qt.UserRole, sub)
            self.dataset_list.addItem(item)
            if sub is active:
                self.dataset_list.setCurrentItem(item)
        # Data sets opened or closed: update the spectra windows and their settings.
        alive = self._data_windows()
        self.spectra_panel.set_available_datasets(self._spectra_data_sets())
        for plot in self._spectra_windows():
            plot.drop_closed(alive)
        for val in self._validation_windows():  # its data set was closed
            if not any(val.data is w for w in alive):
                sub = val.parentWidget()
                if isinstance(sub, QMdiSubWindow):
                    sub.close()
        self._update_actions()

    def _on_dataset_activated(self, item: QListWidgetItem) -> None:
        sub = item.data(Qt.UserRole)
        if sub is not None:
            self.mdi.setActiveSubWindow(sub)

    def _update_window_menu(self) -> None:
        menu = self.window_menu
        menu.clear()
        menu.addAction(self.act_cascade)
        menu.addAction(self.act_tile)
        menu.addAction(self.act_tabbed)
        menu.addSeparator()
        menu.addAction(self.act_next)
        menu.addAction(self.act_previous)
        menu.addAction(self.act_close)
        menu.addAction(self.act_close_all)

        windows = self.mdi.subWindowList()
        if windows:
            menu.addSeparator()
        active = self.mdi.activeSubWindow()
        for i, sub in enumerate(windows, start=1):
            prefix = f"&{i} " if i < 10 else f"{i} "
            action = menu.addAction(prefix + sub.windowTitle())
            action.setCheckable(True)
            action.setChecked(sub is active)
            action.triggered.connect(lambda checked=False, s=sub: self.mdi.setActiveSubWindow(s))
