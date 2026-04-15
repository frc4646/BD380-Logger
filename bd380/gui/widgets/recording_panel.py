"""Recording control panel widget."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)


class RecordingPanel(QGroupBox):
    """Panel for controlling session recording."""

    start_clicked = Signal(str)  # Emits file path
    stop_clicked = Signal()

    def __init__(self) -> None:
        super().__init__("Recording")
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # File path row
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("session.jsonl")
        self.path_edit.setText("session.jsonl")
        self.browse_btn = QPushButton("...")
        self.browse_btn.setFixedWidth(30)
        self.browse_btn.clicked.connect(self._browse_file)
        path_row.addWidget(self.path_edit, stretch=1)
        path_row.addWidget(self.browse_btn)

        # Start/Stop buttons
        button_row = QHBoxLayout()
        self.start_btn = QPushButton("Start Recording")
        self.start_btn.clicked.connect(self._on_start)
        self.stop_btn = QPushButton("Stop Recording")
        self.stop_btn.clicked.connect(self.stop_clicked)
        self.stop_btn.setEnabled(False)
        button_row.addWidget(self.start_btn)
        button_row.addWidget(self.stop_btn)

        layout.addLayout(path_row)
        layout.addLayout(button_row)

    def _browse_file(self) -> None:
        """Open file dialog to select output path."""
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Recording",
            self.path_edit.text() or "session.jsonl",
            "JSONL Files (*.jsonl);;All Files (*)",
        )
        if path:
            self.path_edit.setText(path)

    def _on_start(self) -> None:
        """Handle start button click."""
        path = self.path_edit.text().strip()
        if not path:
            path = "session.jsonl"
        self.start_clicked.emit(path)

    @property
    def file_path(self) -> Path:
        """Get the current file path."""
        text = self.path_edit.text().strip()
        return Path(text) if text else Path("session.jsonl")

    def set_recording(self, recording: bool) -> None:
        """Update UI to reflect recording state."""
        self.start_btn.setEnabled(not recording)
        self.stop_btn.setEnabled(recording)
        self.path_edit.setEnabled(not recording)
        self.browse_btn.setEnabled(not recording)
        if recording:
            self.start_btn.setText("Recording...")
        else:
            self.start_btn.setText("Start Recording")
