"""Discharge control panel widget."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ..config import get_discharge_settings, save_discharge_settings
from ..models.app_state import ConnectionState, DeviceState, DischargeSettings


class ControlPanel(QGroupBox):
    """Panel for discharge control settings."""

    start_clicked = Signal()
    stop_clicked = Signal()

    def __init__(self) -> None:
        super().__init__("Discharge Control")
        self._connected = False
        self._battery_selected = False
        self._device_state: DeviceState = DeviceState.UNKNOWN
        self._setup_ui()
        self._load_settings()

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

        # Timeout setting (hours and minutes, stored as seconds)
        timeout_row = QHBoxLayout()
        timeout_row.addWidget(QLabel("Timeout:"))
        self.timeout_hours_spin = QSpinBox()
        self.timeout_hours_spin.setRange(0, 12)
        self.timeout_hours_spin.setValue(4)  # 4 hours default
        self.timeout_hours_spin.setSuffix(" h")
        timeout_row.addWidget(self.timeout_hours_spin)
        self.timeout_mins_spin = QSpinBox()
        self.timeout_mins_spin.setRange(0, 59)
        self.timeout_mins_spin.setValue(0)
        self.timeout_mins_spin.setSingleStep(5)
        self.timeout_mins_spin.setSuffix(" m")
        timeout_row.addWidget(self.timeout_mins_spin)
        timeout_row.addStretch()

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
        layout.addLayout(timeout_row)
        layout.addLayout(button_row)

        # Save settings when changed
        self.current_spin.valueChanged.connect(self._save_settings)
        self.cutoff_spin.valueChanged.connect(self._save_settings)
        self.timeout_hours_spin.valueChanged.connect(self._save_settings)
        self.timeout_mins_spin.valueChanged.connect(self._save_settings)

    def _load_settings(self) -> None:
        """Load saved discharge settings."""
        current, cutoff, timeout_s = get_discharge_settings()
        self.current_spin.setValue(current)
        self.cutoff_spin.setValue(cutoff)
        self.timeout_hours_spin.setValue(timeout_s // 3600)
        self.timeout_mins_spin.setValue((timeout_s % 3600) // 60)

    def _save_settings(self) -> None:
        """Save current settings to config."""
        timeout_s = self.timeout_hours_spin.value() * 3600 + self.timeout_mins_spin.value() * 60
        save_discharge_settings(self.current_spin.value(), self.cutoff_spin.value(), timeout_s)

    def get_settings(self) -> DischargeSettings:
        """Get current discharge settings from the UI."""
        timeout_s = self.timeout_hours_spin.value() * 3600 + self.timeout_mins_spin.value() * 60
        return DischargeSettings(
            current_A=self.current_spin.value(),
            cutoff_V=self.cutoff_spin.value(),
            timeout_s=timeout_s,
        )

    def set_connection_state(self, state: ConnectionState) -> None:
        """Update button states based on connection."""
        self._connected = state == ConnectionState.CONNECTED
        self._update_button_states()

    def set_device_state(self, state: DeviceState) -> None:
        """Update button states based on device state."""
        self._device_state = state
        self._update_button_states()

    def set_battery_selected(self, selected: bool) -> None:
        """Update whether a battery is selected."""
        self._battery_selected = selected
        self._update_button_states()

    def _update_button_states(self) -> None:
        """Update all button states based on current conditions."""
        if not self._connected:
            self.start_btn.setEnabled(False)
            self.stop_btn.setEnabled(False)
            self.current_spin.setEnabled(False)
            self.cutoff_spin.setEnabled(False)
            self.timeout_hours_spin.setEnabled(False)
            self.timeout_mins_spin.setEnabled(False)
            self.start_btn.setToolTip("Connect to device first")
        elif self._device_state == DeviceState.DISCHARGING:
            self.start_btn.setEnabled(False)
            self.stop_btn.setEnabled(True)
            self.current_spin.setEnabled(False)
            self.cutoff_spin.setEnabled(False)
            self.timeout_hours_spin.setEnabled(False)
            self.timeout_mins_spin.setEnabled(False)
            self.start_btn.setToolTip("")
        else:
            # Connected and idle - check battery selection
            can_start = self._battery_selected
            self.start_btn.setEnabled(can_start)
            self.stop_btn.setEnabled(False)
            self.current_spin.setEnabled(True)
            self.cutoff_spin.setEnabled(True)
            self.timeout_hours_spin.setEnabled(True)
            self.timeout_mins_spin.setEnabled(True)
            if not can_start:
                self.start_btn.setToolTip("Select a battery first")
            else:
                self.start_btn.setToolTip("")
