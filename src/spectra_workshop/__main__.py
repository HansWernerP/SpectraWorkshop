"""Entry point of the Data Viewer: python -m spectra_workshop (Windows, Linux, macOS)."""

import sys

from PySide6.QtWidgets import QApplication

from spectra_workshop.ui.main_window import APP_NAME, MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("DataViewer")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
