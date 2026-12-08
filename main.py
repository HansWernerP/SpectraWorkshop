"""Entry point for the Data Viewer application (Windows, Linux, macOS)."""

import sys

from PySide6.QtWidgets import QApplication

from main_window import APP_NAME, MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("DataViewer")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
