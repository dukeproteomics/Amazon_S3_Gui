#!/usr/bin/env python3
"""
S3 Backup Manager - Main Entry Point
"""

import sys
from PyQt6.QtWidgets import QApplication
from ui.main_window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("S3 Backup Manager")
    app.setOrganizationName("BackupManager")

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()


    