"""Live status display panel widget."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QGridLayout, QGroupBox, QLabel, QProgressBar

from ..formatting import duration

if TYPE_CHECKING:
    from bd380.protocol import Sample


class StatusPanel(QGroupBox):
    """Panel displaying live sample values."""

    def __init__(self) -> None:
        super().__init__("Live Values")
        self._expected_Ah: float | None = None
        self._expected_source = ""
        self._timeout_s: int | None = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QGridLayout(self)
        layout.setHorizontalSpacing(8)
        layout.setColumnStretch(1, 1)
        layout.setColumnStretch(3, 1)

        # Two columns of (label, attribute, default); voltage and capacity are shown larger.
        pairs = [
            (("Voltage", "voltage_value", "-- V"), ("Capacity", "capacity_value", "-- Ah")),
            (("Current", "current_value", "-- A"), ("Energy", "energy_value", "-- Wh")),
            (("Elapsed", "elapsed_value", "--:--"), ("Remaining", "remaining_value", "--")),
            (("Temp", "temp_value", "-- °C"), ("Resistance", "resistance_value", "-- mΩ")),
        ]
        for row, pair in enumerate(pairs):
            for col, (text, attr, default) in enumerate(pair):
                key = QLabel(text)
                key.setStyleSheet("color: #888;")
                value = QLabel(default)
                size = 18 if attr in ("voltage_value", "capacity_value") else 14
                value.setStyleSheet(f"font-weight: bold; font-size: {size}px;")
                setattr(self, attr, value)
                layout.addWidget(key, row, col * 2)
                layout.addWidget(value, row, col * 2 + 1)

        state_key = QLabel("State")
        state_key.setStyleSheet("color: #888;")
        self.state_value = QLabel("UNKNOWN")
        self.state_value.setStyleSheet("font-weight: bold; font-size: 14px;")
        layout.addWidget(state_key, len(pairs), 0)
        layout.addWidget(self.state_value, len(pairs), 1, 1, 3)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(True)
        self.progress.setFormat("--")
        layout.addWidget(self.progress, len(pairs) + 1, 0, 1, 4)

    def set_target(
        self, expected_Ah: float | None, source: str = "", timeout_s: int | None = None
    ) -> None:
        """Set what the current run is expected to deliver, for ETA and progress.

        Args:
            expected_Ah: Capacity expected at cutoff (last test at these settings, or fleet median).
            source: Short description shown in the tooltip, e.g. "last test".
            timeout_s: Run timeout; the ETA never exceeds the time left before it.
        """
        self._expected_Ah = expected_Ah
        self._expected_source = source
        self._timeout_s = timeout_s
        tip = f"Estimated from {source}: {expected_Ah:.2f} Ah" if expected_Ah else ""
        self.progress.setToolTip(tip)
        self.remaining_value.setToolTip(tip)

    def _update_eta(self, sample: Sample) -> None:
        if sample.state != 1 or sample.current_mA <= 0:
            self.remaining_value.setText("--")
            return
        delivered_Ah = sample.capacity_mAh / 1000
        current_A = sample.current_mA / 1000
        time_left = None
        if self._timeout_s:
            time_left = max(0, self._timeout_s - sample.elapsed_s)

        if self._expected_Ah:
            fraction = min(1.0, delivered_Ah / self._expected_Ah)
            self.progress.setValue(int(fraction * 1000))
            self.progress.setFormat(f"{fraction * 100:.0f}% of {self._expected_Ah:.1f} Ah")
            eta = max(0.0, self._expected_Ah - delivered_Ah) / current_A * 3600
            if time_left is not None and time_left < eta:
                self.remaining_value.setText(f"{duration(time_left)} (timeout)")
            else:
                self.remaining_value.setText(f"~{duration(eta)}")
        elif time_left is not None:
            self.progress.setValue(int(sample.elapsed_s / self._timeout_s * 1000))
            self.progress.setFormat(f"{duration(sample.elapsed_s)} of {duration(self._timeout_s)}")
            self.remaining_value.setText(f"≤ {duration(time_left)} (timeout)")

    def update_sample(self, sample: Sample) -> None:
        """Update display with new sample values."""
        self._update_eta(sample)
        self.voltage_value.setText(f"{sample.voltage_mV / 1000:.3f} V")
        self.current_value.setText(f"{sample.current_mA / 1000:.2f} A")
        self.capacity_value.setText(f"{sample.capacity_mAh / 1000:.3f} Ah")
        self.energy_value.setText(f"{sample.energy_mWh / 1000:.3f} Wh")
        self.temp_value.setText(f"{sample.temp_C} °C")
        self.resistance_value.setText(f"{sample.resistance_mOhm} mΩ")

        # Use device's elapsed time directly - survives connection drops
        hours, rem = divmod(sample.elapsed_s, 3600)
        self.elapsed_value.setText(f"{hours}:{rem // 60:02d}:{rem % 60:02d}")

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
        self.remaining_value.setText("--")
        self.progress.setValue(0)
        self.progress.setFormat("--")
        self.state_value.setText("UNKNOWN")
        self.state_value.setStyleSheet("font-weight: bold; font-size: 14px;")
