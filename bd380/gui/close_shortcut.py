"""⌘W (Ctrl+W elsewhere) closes the frontmost window, dialogs included."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import QApplication

# Qt's Ctrl is the Command key on macOS.
CLOSE_KEY = QKeySequence(Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_W)


class CloseWindowShortcut(QObject):
    """Application-wide event filter, so it works in modal dialogs too."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress and self._is_close(event):
            window = QApplication.activeWindow()
            if window is not None:
                window.close()
                return True
        return False

    @staticmethod
    def _is_close(event: QKeyEvent) -> bool:
        if event.matches(QKeySequence.StandardKey.Close):
            return True
        return QKeySequence(event.keyCombination()) == CLOSE_KEY


def install(app: QApplication) -> CloseWindowShortcut:
    """Install the filter; keep the returned object alive for the app's lifetime."""
    shortcut = CloseWindowShortcut(app)
    app.installEventFilter(shortcut)
    return shortcut
