# SpectraWorkshop – Data Viewer

A desktop program to view, edit and analyse NIR spectra and their reference data,
built with Python and [PySide6](https://doc.qt.io/qtforpython/) (Qt).

It reads WinISI files, JCAMP-DX, CSV and Excel, shows every data set as a table and the
spectra as plots, and writes WinISI files that WinISI can read again.

## Features

- **Import:** WinISI (`.cal`, `.nir`, `.chk`, `.red`), JCAMP-DX (`.dx`, `.jdx`), CSV and Excel.
- **Export:** Excel and WinISI (`.cal`, `.nir`, `.chk`). Data read from WinISI is written back byte for byte.
- **Projects:** Save and open all open data sets as one Excel workbook (one sheet per table).
- **Tables:** Column groups (Sample ID, reference values, categorical, date/time, spectra …),
  hide/show/rename columns, sort the display by a click on a column header,
  spectra shown expanded, collapsed or hidden.
- **Samples:** Select samples (by row, sample info, every i-th, random), ignore, restore or delete
  them, average, merge data sets, import reference values.
- **Graphics:** Spectra plots with math treatments (SNV, Detrend, Derivative – also in the
  WinISI form), histogram and XY plot.
- **Analysis:** Prediction with WinISI equation files (`.eqa`, with Global H and Neighbourhood H
  from the `.pca` and `.lib` files) and validation statistics (Bias, SEP, SEP(C), slope).
- **Undo/Redo** for every change of a table.

## Requirements

- Python 3.10 or newer
- The packages in [requirements.txt](requirements.txt): PySide6, pandas, numpy, openpyxl

## Installation

```bash
git clone https://github.com/HansWernerP/SpectraWorkshop.git
cd SpectraWorkshop
python -m venv .venv
```

Activate the virtual environment and install the packages:

```bash
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

## Start

```bash
python main.py
```

On Windows you can also double-click **`Data Viewer.bat`**. It starts the program without a
console window and uses the `.venv` of the project if there is one.

## Project structure

| File | Content |
|------|---------|
| `main.py` | Entry point |
| `main_window.py` | Main window: menus, toolbar, docks, MDI area |
| `data_window.py`, `dataframe_model.py` | Table of a data set (pandas DataFrame in a Qt view) |
| `properties_panel.py` | Properties dock: file information and column groups |
| `column_types.py` | Column groups and their detection |
| `winisi.py`, `winisi_writer.py` | Read and write WinISI files |
| `jcamp.py` | Read JCAMP-DX files |
| `excel_io.py` | Excel export/import and project files |
| `spectra_plot.py`, `spectra_settings_panel.py` | Spectra plots |
| `math_treatments.py`, `math_treatments_panel.py` | SNV, Detrend, Derivative |
| `prediction.py`, `prediction_dialog.py`, `eqa.py` | Prediction with WinISI equations |
| `validation.py`, `validation_window.py` | Predicted against reference values |
| `undo_commands.py` | Undo/redo steps |

## Note

WinISI is a product of FOSS. This project is not affiliated with FOSS; the file formats
were implemented from files written by WinISI.

## License

[MIT](LICENSE)
