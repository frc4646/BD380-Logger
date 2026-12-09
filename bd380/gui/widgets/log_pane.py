"""Event log: connection changes, runs starting and ending, and errors."""

from __future__ import annotations

import html
import logging
from datetime import datetime

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QPlainTextEdit

COLORS = {"info": None, "success": "#27ae60", "warning": "#f39c12", "error": "#e74c3c"}
MAX_LINES = 2000


class LogPane(QPlainTextEdit):
    """Read-only, timestamped event list."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(MAX_LINES)
        self.setPlaceholderText("Connection events, runs and errors appear here.")

    def add(self, message: str, level: str = "info") -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        text = html.escape(message)
        color = COLORS.get(level)
        if color:
            text = f"<span style='color:{color}'>{text}</span>"
        self.appendHtml(f"<span style='color:#888'>{stamp}</span>&nbsp;&nbsp;{text}")


class _Relay(QObject):
    message = Signal(str, str)


class QtLogHandler(logging.Handler):
    """Forwards Python log records (bleak, bd380) to a LogPane, thread-safely."""

    def __init__(self, pane: LogPane, level: int = logging.WARNING) -> None:
        super().__init__(level)
        self._relay = _Relay()
        self._relay.message.connect(pane.add)
        self.setFormatter(logging.Formatter("%(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        level = "error" if record.levelno >= logging.ERROR else "warning"
        try:
            self._relay.message.emit(self.format(record), level)
        except RuntimeError:
            pass  # pane already destroyed during shutdown
