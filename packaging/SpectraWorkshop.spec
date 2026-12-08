# PyInstaller build of SpectraWorkshop for Windows.
#
# One folder ("onedir"): SpectraWorkshop.exe with the Python interpreter and all libraries
# in the folder _internal next to it. Nothing is unpacked at a start, so the program starts
# fast; the whole folder is what you give to other people (e.g. as a zip file).
#
# Build:  packaging\build_windows.bat   (or: pyinstaller packaging\SpectraWorkshop.spec)

from pathlib import Path

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(SRC)],
    datas=[(str(SRC / "spectra_workshop" / "resources"), "spectra_workshop/resources")],
    hiddenimports=[],
    excludes=["tkinter", "unittest", "pydoc", "matplotlib", "IPython", "PyQt5", "PyQt6"],
    noarchive=False,
)
# The program uses only QtCore, QtGui and QtWidgets (all text is English). Leave out the Qt
# parts that the PySide6 hooks add anyway: QML/Quick, PDF, network, virtual keyboard, the
# software OpenGL renderer and the Qt translations (about 70 MB less).
UNUSED_QT = (
    "Qt6Qml", "Qt6Quick", "Qt6Pdf", "Qt6Network", "Qt6VirtualKeyboard", "Qt6OpenGL.dll",
    "opengl32sw.dll", "PySide6/translations", "PySide6\\translations",
    "plugins/networkinformation", "plugins\\networkinformation", "plugins/tls", "plugins\\tls",
    "plugins/platforminputcontexts", "plugins\\platforminputcontexts", "qpdf.dll",
)


def _used(entries):
    return [e for e in entries if not any(part in e[0] for part in UNUSED_QT)]


a.binaries = _used(a.binaries)
a.datas = _used(a.datas)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,  # onedir: the libraries stay as files in _internal
    name="SpectraWorkshop",
    icon=str(SRC / "spectra_workshop" / "resources" / "spectra_workshop.ico"),
    console=False,          # a window program: no console window
    upx=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name="SpectraWorkshop",
    upx=False,
)
