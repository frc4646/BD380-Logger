"""Discharge control panel widget."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ..models.app_state import ConnectionState, DeviceState, DischargeSettings


class ControlPanel(QGroupBox):
    """Panel for discharge control settings."""

    start_clicked = Signal()
    stop_clicked = Signal()

    def __init__(self) -> None:
        super().__init__("Discharge Control")
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # Current setting
        current_row = QHBoxLayout()
        current_row.addWidget(QLabel("Current:"))
        self.current_spin = QDoubleSpinBox()
        self.current_spin.setRange(0.1, 10.0)
        self.current_spin.setValue(1.5)
        self.current_spin.setSingleStep(0.1)
        self.current_spin.setSuffix(" A")
        self.current_spin.setDecimals(1)
        current_row.addWidget(self.current_spin)
        current_row.addStretch()

        # Cutoff voltage setting
        cutoff_row = QHBoxLayout()
        cutoff_row.addWidget(QLabel("Cutoff:"))
        self.cutoff_spin = QDoubleSpinBox()
        self.cutoff_spin.setRange(6.0, 14.0)
        self.cutoff_spin.setValue(10.5)
        self.cutoff_spin.setSingleStep(0.1)
        self.cutoff_spin.setSuffix(" V")
        self.cutoff_spin.setDecimals(1)
        cutoff_row.addWidget(self.cutoff_spin)
        cutoff_row.addStretch()

        # Start/Stop buttons
        button_row = QHBoxLayout()
        self.start_btn = QPushButton("Start")
        self.start_btn.clicked.connect(self.start_clicked)
        self.start_btn.setEnabled(False)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop_clicked)
        self.stop_btn.setEnabled(False)
        button_row.addWidget(self.start_btn)
        button_row.addWidget(self.stop_btn)

        layout.addLayout(current_row)
        layout.addLayout(cutoff_row)
        layout.addLayout(button_row)

    def get_settings(self) -> DischargeSettings:
        """Get current discharge settings from the UI."""
        return DischargeSettings(
            current_A=self.current_spin.value(),
            cutoff_V=self.cutoff_spin.value(),
        )

    def set_connection_state(self, state: ConnectionState) -> None:
        """Update button states based on connection."""
        connected = state == ConnectionState.CONNECTED
        self.start_btn.setEnabled(connected)
        self.stop_btn.setEnabled(connected)
        self.current_spin.setEnabled(connected)
        self.cutoff_spin.setEnabled(connected)

    def set_device_state(self, state: DeviceState) -> None:
        """Update button states based on device state."""
        if state == DeviceState.DISCHARGING:
            self.start_btn.setEnabled(False)
            self.stop_btn.setEnabled(True)
            self.current_spin.setEnabled(False)
            self.cutoff_spin.setEnabled(False)
        elif state == DeviceState.IDLE:
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            self.current_spin.setEnabled(True)
            self.cutoff_spin.setEnabled(True)
