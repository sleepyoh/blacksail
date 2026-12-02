"""PySide6 GUI. It only reads configs through the core library and runs the CLI for jobs."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("blacksail: the GUI needs PySide6 (pacman -S pyside6)", file=sys.stderr)
        return 1
    from blacksail.gui.window import MainWindow

    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("blacksail")
    app.setDesktopFileName("blacksail")
    from PySide6.QtGui import QIcon

    app.setWindowIcon(QIcon.fromTheme("blacksail", QIcon.fromTheme("wine")))
    w = MainWindow()
    w.show()
    return app.exec()
