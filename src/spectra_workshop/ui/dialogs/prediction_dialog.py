"""Analysis > Prediction: predicted values, Global H and Neighbourhood H of every equation of a
WinISI equation file (*.eqa) for the samples of a data set (as the WinISI program MONITOR)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from spectra_workshop.core.column_types import WINISI_RAW_ATTR, ColumnType
from spectra_workshop.core.prediction import (
    PredictionResult,
    companion_file,
    match_wavelengths,
    predict,
    read_equations,
    read_library_scores,
    read_pca,
)

DIR_KEY = "paths/last_eqa_dir"


def prediction_columns(name: str) -> tuple[str, str, str]:
    """Column names of one equation: predicted value, Global H, Neighbourhood H."""
    return f"{name} (NIR)", f"{name} GH", f"{name} NH"


def run_prediction(window, eqa_path: Path) -> tuple[list[PredictionResult], list[str]]:
    """Predict all equations for the samples of window. Returns the results and notes for the user."""
    eqa = read_equations(eqa_path)
    columns = [i for i, t in enumerate(window.column_types) if t == ColumnType.SPECTRA]
    axis = [float(str(window.df.columns[i]).strip()) for i in columns]
    index = match_wavelengths(eqa, axis)
    spectra = window.df.iloc[:, [columns[i] for i in index]].to_numpy(dtype=float)

    notes = []
    if len(axis) != eqa.npoints:
        notes.append(f"The data set has {len(axis)} data points, the equation file {eqa.npoints}: only the "
                     "data points at the wavelengths of the equation file were used (no resampling).")
    pca = library = None
    pca_path, lib_path = companion_file(eqa_path, ".pca"), companion_file(eqa_path, ".lib")
    if pca_path is None:
        if any(eq.type == 1 for eq in eqa.equations):
            notes.append(f"No PCA file ({eqa_path.stem}.pca) found: no Global H and Neighbourhood H values.")
    else:
        pca = read_pca(pca_path)
        if lib_path is None:
            notes.append(f"No score file ({eqa_path.stem}.lib) found: no Neighbourhood H values.")
        else:
            library = read_library_scores(lib_path)
    if np.isnan(spectra).any():
        notes.append("Samples with missing spectral values get no results.")
    return predict(eqa, spectra, pca, library), notes


def add_prediction_columns(window, results: list[PredictionResult], eqa_name: str) -> None:
    """Write the results into the table (one undo step). Columns of an earlier prediction with
    the same names are overwritten, new ones are added at the end."""
    df = window.df.copy()
    types = list(window.column_types)
    hidden = [window.is_column_hidden(i) for i in range(df.shape[1])]
    for r in results:
        for name, values, col_type in zip(prediction_columns(r.name), (r.values, r.gh, r.nh),
                                          (ColumnType.ESTIMATE, ColumnType.MD_VALUE, ColumnType.MD_VALUE)):
            values = pd.Series(np.round(np.asarray(values, dtype=float), 6), index=df.index)
            if name in df.columns:
                col = list(df.columns).index(name)
                df[name] = values
                types[col] = col_type
            else:
                df[name] = values
                types.append(col_type)
                hidden.append(False)
    window.replace_table(df, types, hidden, window.source_attrs.get(WINISI_RAW_ATTR),
                         f"Prediction with {eqa_name}")


class PredictionDialog(QDialog):
    """Choose the equation file and the data set."""

    def __init__(self, windows: list, current=None, parent=None, title: str = "Prediction") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.settings = QSettings()
        self._windows = list(windows)

        self.file_edit = QLineEdit()
        self.file_edit.setPlaceholderText("WinISI equation file (*.eqa)")
        self.file_edit.textChanged.connect(self._update)
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        file_row = QHBoxLayout()
        file_row.addWidget(self.file_edit, 1)
        file_row.addWidget(browse)

        self.data_combo = QComboBox()
        for w in self._windows:
            self.data_combo.addItem(w.windowTitle())
        if current in self._windows:
            self.data_combo.setCurrentIndex(self._windows.index(current))

        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(60)

        form = QFormLayout()
        form.addRow("Equation file:", file_row)
        form.addRow("Data set:", self.data_combo)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Predict")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.info)
        layout.addWidget(QLabel("For every equation the columns '<name> (NIR)', '<name> GH' and "
                                "'<name> NH' are added to the data set."))
        layout.addWidget(self.buttons)
        self.resize(560, self.sizeHint().height())
        self._update()

    @property
    def eqa_path(self) -> Path:
        return Path(self.file_edit.text().strip())

    @property
    def window(self):
        return self._windows[self.data_combo.currentIndex()]

    def _browse(self) -> None:
        start = self.file_edit.text().strip() or self.settings.value(DIR_KEY, str(Path.cwd()))
        name, _ = QFileDialog.getOpenFileName(self, "Equation File", start,
                                              "WinISI Equation Files (*.eqa *.EQA);;All Files (*)")
        if name:
            self.settings.setValue(DIR_KEY, str(Path(name).parent))
            self.file_edit.setText(name)

    def _update(self) -> None:
        path = self.eqa_path
        ok = False
        if not self.file_edit.text().strip():
            text = "Choose an equation file."
        elif not path.is_file():
            text = "The file does not exist."
        else:
            try:
                eqa = read_equations(path)
                names = ", ".join(eq.name for eq in eqa.equations)
                pca, lib = companion_file(path, ".pca"), companion_file(path, ".lib")
                text = (f"{len(eqa.equations)} equation(s): {names}<br>"
                        f"{eqa.npoints} data points, {eqa.wavelengths[0]:g}-{eqa.wavelengths[-1]:g}<br>"
                        f"Global H: {pca.name if pca else 'no PCA file'} &nbsp; "
                        f"Neighbourhood H: {lib.name if lib and pca else 'no score file (.lib)'}")
                ok = True
            except (OSError, ValueError) as exc:
                text = f"<span style='color:#b00'>{exc}</span>"
        self.info.setText(text)
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(ok and bool(self._windows))
