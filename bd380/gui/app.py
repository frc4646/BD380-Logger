"""Application entry point with qasync event loop integration."""

from __future__ import annotations

import asyncio
import sys

from PySide6.QtWidgets import QApplication
import qasync

from .main_window import MainWindow


def main() -> None:
    """Launch the BD380 Logger GUI."""
    app = QApplication(sys.argv)
    app.setApplicationName("BD380 Logger")

    # Create qasync event loop that integrates with Qt
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    window = MainWindow()
    window.show()

    with loop:
        loop.run_forever()


if __name__ == "__main__":
    main()
