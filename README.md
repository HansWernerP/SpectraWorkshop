# SpectraWorkshop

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

Activate the virtual environment and install the program with its packages:

```bash
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -e .
```

## Start

```bash
spectra-workshop
```

or `python -m spectra_workshop`.

On Windows you can also double-click **`SpectraWorkshop.bat`**. It starts the program without a
console window and uses the `.venv` of the project if there is one; it works without
`pip install -e .` as long as the packages of `requirements.txt` are installed.

## Windows program (without Python)

A ready-to-run Windows version is available under
[Releases](https://github.com/HansWernerP/SpectraWorkshop/releases): download the ZIP file,
unpack it and start `SpectraWorkshop\SpectraWorkshop.exe`. The program is not signed, so
Windows SmartScreen may warn at the first start ("More info" → "Run anyway").

`packaging\build_windows.bat` builds a Windows program with
[PyInstaller](https://pyinstaller.org):

```bat
.venv\Scripts\pip install -e . pyinstaller
packaging\build_windows.bat
```

The result is the folder `dist\SpectraWorkshop` with `SpectraWorkshop.exe` and the Python
interpreter and libraries in `_internal`. Nothing is unpacked at a start, so the program
starts in about a second. Copy or zip the whole folder to run it on a computer without Python.
`packaging\make_release.py` adds the license texts of the bundled software and writes the
release ZIP file `dist\SpectraWorkshop-<version>-windows-x64.zip`.

## Project structure

```
SpectraWorkshop/
├── src/spectra_workshop/
│   ├── __main__.py              entry point (python -m spectra_workshop)
│   ├── core/                    data and computations, no user interface
│   │   ├── column_types.py      column groups and their detection
│   │   ├── formats.py           number and date formats
│   │   ├── preferences.py       settings of the program
│   │   ├── math_treatments.py   SNV, Detrend, Derivative
│   │   ├── prediction.py        prediction with WinISI equations
│   │   └── validation.py        predicted against reference values
│   ├── fileio/                  reading and writing files
│   │   ├── winisi.py            read WinISI files
│   │   ├── winisi_writer.py     write WinISI files
│   │   ├── jcamp.py             read JCAMP-DX files
│   │   ├── excel_io.py          Excel export/import and project files
│   │   └── eqa.py               WinISI equation files
│   └── ui/                      user interface (PySide6)
│       ├── main_window.py       menus, toolbar, docks, MDI area
│       ├── data_window.py       table of a data set
│       ├── dataframe_model.py   pandas DataFrame as Qt model
│       ├── properties_panel.py  file information and column groups
│       ├── spectra_plot.py      spectra plots
│       ├── ...
│       └── dialogs/             dialogs (average, merge, prediction, preferences, ...)
├── packaging/                   Windows program (PyInstaller) and program icon
├── SpectraWorkshop.bat          start on Windows
├── pyproject.toml               package and dependencies
├── requirements.txt
├── LICENSE
└── README.md
```

## Note

WinISI is a product of FOSS. This project is not affiliated with FOSS; the file formats
were implemented from files written by WinISI.

## License

[MIT](LICENSE)
