"""Entry point of SpectraWorkshop: python -m spectra_workshop (Windows, Linux, macOS)."""

import sys
from importlib.resources import files

from PySide6.QtCore import QSettings
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from spectra_workshop.ui.main_window import APP_NAME, MainWindow

ORGANIZATION = "SpectraWorkshop"
# Settings of the earlier program name "Data Viewer": taken over once.
LEGACY_ORGANIZATION = "DataViewer"
LEGACY_APP_NAME = "Data Viewer"


def migrate_settings() -> None:
    """Copy the settings of the earlier program name if there are no settings yet."""
    settings = QSettings()
    if settings.allKeys():
        return
    old = QSettings(LEGACY_ORGANIZATION, LEGACY_APP_NAME)
    for key in old.allKeys():
        settings.setValue(key, old.value(key))
    settings.sync()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORGANIZATION)
    app.setWindowIcon(QIcon(str(files("spectra_workshop") / "resources" / "spectra_workshop.png")))
    migrate_settings()
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
