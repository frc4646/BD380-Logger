"""Live status display panel widget."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QGroupBox, QLabel

if TYPE_CHECKING:
    from bd380.protocol import Sample


class StatusPanel(QGroupBox):
    """Panel displaying live sample values."""

    def __init__(self) -> None:
        super().__init__("Live Values")
        self._elapsed_seconds = 0  # Track elapsed time only during discharge
        self._last_sample_t: float | None = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QGridLayout(self)

        # Create label pairs: (label text, attribute name, default value)
        labels = [
            ("Voltage:", "voltage_value", "-- V"),
            ("Current:", "current_value", "-- A"),
            ("Capacity:", "capacity_value", "-- Ah"),
            ("Energy:", "energy_value", "-- Wh"),
            ("Temperature:", "temp_value", "-- °C"),
            ("Resistance:", "resistance_value", "-- mΩ"),
            ("Elapsed:", "elapsed_value", "--:--"),
            ("State:", "state_value", "UNKNOWN"),
        ]

        for row, (text, attr, default) in enumerate(labels):
            key_label = QLabel(text)
            key_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            value_label = QLabel(default)
            value_label.setStyleSheet("font-weight: bold; font-size: 14px;")
            setattr(self, attr, value_label)
            layout.addWidget(key_label, row, 0)
            layout.addWidget(value_label, row, 1)

    def update_sample(self, sample: Sample) -> None:
        """Update display with new sample values."""
        self.voltage_value.setText(f"{sample.voltage_mV / 1000:.3f} V")
        self.current_value.setText(f"{sample.current_mA / 1000:.2f} A")
        self.capacity_value.setText(f"{sample.capacity_mAh / 1000:.3f} Ah")
        self.energy_value.setText(f"{sample.energy_mWh / 1000:.3f} Wh")
        self.temp_value.setText(f"{sample.temp_C} °C")
        self.resistance_value.setText(f"{sample.resistance_mOhm} mΩ")

        # Track elapsed time only when discharging
        if sample.state == 1:  # DISCHARGING
            if self._last_sample_t is not None:
                delta = sample.t - self._last_sample_t
                if delta > 0:
                    self._elapsed_seconds += delta
        self._last_sample_t = sample.t

        # Format elapsed time as MM:SS
        elapsed_int = int(self._elapsed_seconds)
        minutes = elapsed_int // 60
        seconds = elapsed_int % 60
        self.elapsed_value.setText(f"{minutes:02d}:{seconds:02d}")

        # State with color coding
        if sample.state == 1:  # DISCHARGING
            self.state_value.setText("DISCHARGING")
            self.state_value.setStyleSheet(
                "font-weight: bold; font-size: 14px; color: #e74c3c;"
            )
        elif sample.state == 2:  # IDLE
            self.state_value.setText("IDLE")
            self.state_value.setStyleSheet(
                "font-weight: bold; font-size: 14px; color: #27ae60;"
            )
        elif sample.state == 3:  # COMPLETE (cutoff reached)
            self.state_value.setText("COMPLETE")
            self.state_value.setStyleSheet(
                "font-weight: bold; font-size: 14px; color: #3498db;"
            )
        else:
            self.state_value.setText(f"0x{sample.state:02X}")
            self.state_value.setStyleSheet("font-weight: bold; font-size: 14px;")

    def clear(self) -> None:
        """Reset display to default values."""
        self.voltage_value.setText("-- V")
        self.current_value.setText("-- A")
        self.capacity_value.setText("-- Ah")
        self.energy_value.setText("-- Wh")
        self.temp_value.setText("-- °C")
        self.resistance_value.setText("-- mΩ")
        self.elapsed_value.setText("--:--")
        self.state_value.setText("UNKNOWN")
        self.state_value.setStyleSheet("font-weight: bold; font-size: 14px;")
        # Reset elapsed tracking
        self._elapsed_seconds = 0
        self._last_sample_t = None
