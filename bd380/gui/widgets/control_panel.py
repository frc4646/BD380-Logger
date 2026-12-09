"""Discharge settings and Start/Stop."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ... import reference
from ...protocol import MAX_CURRENT_A
from ..config import get_discharge_settings, save_discharge_settings
from ..models.app_state import ConnectionState, DeviceState, DischargeSettings

MAX_TIMEOUT_S = 14400  # 4 h — the longest run we support

# (label, cutoff V) — end-of-discharge voltages for common 12 V-class packs.
CUTOFF_PRESETS = [
    ("Lead-acid, 1.75 V/cell", 10.5),
    ("Lead-acid, 1.80 V/cell", 10.8),
    ("LiFePO₄ 4S", 10.0),
    ("Li-ion 3S", 9.0),
]
CUSTOM = "Custom"


class ControlPanel(QGroupBox):
    """Current, cutoff and timeout settings plus Start/Stop."""

    start_clicked = Signal()
    stop_clicked = Signal()
    settings_changed = Signal()  # current or cutoff changed

    def __init__(self) -> None:
        super().__init__("Run")
        self._connected = False
        self._device_state: DeviceState = DeviceState.UNKNOWN
        self._setup_ui()
        self._load_settings()
        self._update_button_states()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self.current_spin = QDoubleSpinBox()
        self.current_spin.setRange(0.1, MAX_CURRENT_A)
        self.current_spin.setSingleStep(0.1)
        self.current_spin.setDecimals(1)
        self.current_spin.setSuffix(" A")
        form.addRow("Current:", self.current_spin)

        self.preset_combo = QComboBox()
        for label, volts in CUTOFF_PRESETS:
            self.preset_combo.addItem(label, volts)
        self.preset_combo.addItem(CUSTOM, None)
        self.preset_combo.setToolTip("Sets the cutoff voltage for a 12 V-class pack")
        form.addRow("Chemistry:", self.preset_combo)

        self.cutoff_spin = QDoubleSpinBox()
        self.cutoff_spin.setRange(6.0, 14.0)
        self.cutoff_spin.setSingleStep(0.1)
        self.cutoff_spin.setDecimals(1)
        self.cutoff_spin.setSuffix(" V")
        form.addRow("Cutoff:", self.cutoff_spin)

        timeout_row = QHBoxLayout()
        self.timeout_hours_spin = QSpinBox()
        self.timeout_hours_spin.setRange(0, MAX_TIMEOUT_S // 3600)
        self.timeout_hours_spin.setSuffix(" h")
        self.timeout_mins_spin = QSpinBox()
        self.timeout_mins_spin.setRange(0, 59)
        self.timeout_mins_spin.setSingleStep(5)
        self.timeout_mins_spin.setSuffix(" m")
        timeout_row.addWidget(self.timeout_hours_spin)
        timeout_row.addWidget(self.timeout_mins_spin)
        form.addRow("Timeout:", timeout_row)

        standard_row = QHBoxLayout()
        self.standard_btn = QPushButton("Standard Test")
        self.standard_btn.setToolTip(
            f"{reference.STANDARD_CURRENT_A:g} A to {reference.STANDARD_CUTOFF_V:.1f} V — "
            "the test every battery is compared on"
        )
        self.standard_btn.clicked.connect(self.use_standard_test)
        self.test_label = QLabel()
        standard_row.addWidget(self.standard_btn)
        standard_row.addWidget(self.test_label, 1)
        layout.addLayout(standard_row)

        self.target_label = QLabel()
        self.target_label.setWordWrap(True)
        layout.addWidget(self.target_label)

        button_row = QHBoxLayout()
        self.start_btn = QPushButton("Start")
        self.start_btn.setStyleSheet("font-weight: bold;")
        self.start_btn.clicked.connect(self.start_clicked)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop_clicked)
        button_row.addWidget(self.start_btn)
        button_row.addWidget(self.stop_btn)
        layout.addLayout(button_row)

        self.preset_combo.currentIndexChanged.connect(self._on_preset)
        self.cutoff_spin.valueChanged.connect(self._sync_preset)
        self.current_spin.valueChanged.connect(self._save_settings)
        self.cutoff_spin.valueChanged.connect(self._save_settings)
        for spin in (self.current_spin, self.cutoff_spin):
            spin.valueChanged.connect(self._update_test_label)
            spin.valueChanged.connect(self.settings_changed)
        self.timeout_hours_spin.valueChanged.connect(self._clamp_timeout)
        self.timeout_hours_spin.valueChanged.connect(self._save_settings)
        self.timeout_mins_spin.valueChanged.connect(self._save_settings)

    # --- settings ---

    def _load_settings(self) -> None:
        current, cutoff, timeout_s = get_discharge_settings()
        timeout_s = min(int(timeout_s), MAX_TIMEOUT_S)
        self.current_spin.setValue(current)
        self.cutoff_spin.setValue(cutoff)
        self.timeout_hours_spin.setValue(timeout_s // 3600)
        self.timeout_mins_spin.setValue((timeout_s % 3600) // 60)
        self._clamp_timeout()
        self._sync_preset()
        self._update_test_label()

    def use_standard_test(self) -> None:
        """Set the standard test's current, cutoff and timeout."""
        self.current_spin.setValue(reference.STANDARD_CURRENT_A)
        self.cutoff_spin.setValue(reference.STANDARD_CUTOFF_V)
        self.timeout_hours_spin.setValue(reference.STANDARD_TIMEOUT_S // 3600)
        self.timeout_mins_spin.setValue((reference.STANDARD_TIMEOUT_S % 3600) // 60)

    def _update_test_label(self) -> None:
        if reference.is_standard(self.current_spin.value(), self.cutoff_spin.value()):
            self.test_label.setText("✓ Standard test")
            self.test_label.setStyleSheet("color: #2ecc71;")
        else:
            self.test_label.setText("Custom settings")
            self.test_label.setStyleSheet("")

    def _on_preset(self, index: int) -> None:
        volts = self.preset_combo.itemData(index)
        if volts is not None:
            self.cutoff_spin.setValue(volts)

    def _sync_preset(self) -> None:
        """Show the preset matching the cutoff, or Custom."""
        value = round(self.cutoff_spin.value(), 1)
        index = next(
            (i for i, (_label, v) in enumerate(CUTOFF_PRESETS) if abs(v - value) < 0.05),
            len(CUTOFF_PRESETS),
        )
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(index)
        self.preset_combo.blockSignals(False)

    def _timeout_s(self) -> int:
        timeout_s = self.timeout_hours_spin.value() * 3600 + self.timeout_mins_spin.value() * 60
        return max(60, min(MAX_TIMEOUT_S, timeout_s))

    def _clamp_timeout(self) -> None:
        """Keep hours+minutes within the 4 h maximum."""
        at_max_hours = self.timeout_hours_spin.value() * 3600 >= MAX_TIMEOUT_S
        self.timeout_mins_spin.setMaximum(0 if at_max_hours else 59)

    def _save_settings(self) -> None:
        save_discharge_settings(self.current_spin.value(), self.cutoff_spin.value(), self._timeout_s())

    def get_settings(self) -> DischargeSettings:
        return DischargeSettings(
            current_A=self.current_spin.value(),
            cutoff_V=self.cutoff_spin.value(),
            timeout_s=self._timeout_s(),
        )

    def set_battery_label(self, label: str | None) -> None:
        """Show which battery the next run will be recorded against."""
        if label:
            self.target_label.setText(f"Records to: <b>{label}</b>")
            self.target_label.setStyleSheet("")
        else:
            self.target_label.setText("Records to: <i>no battery</i> (assign it afterwards)")
            self.target_label.setStyleSheet("color: #f39c12;")

    # --- state ---

    def set_connection_state(self, state: ConnectionState) -> None:
        self._connected = state == ConnectionState.CONNECTED
        self._update_button_states()

    def set_device_state(self, state: DeviceState) -> None:
        self._device_state = state
        self._update_button_states()

    def _update_button_states(self) -> None:
        running = self._connected and self._device_state == DeviceState.DISCHARGING
        idle = self._connected and not running
        self.start_btn.setEnabled(idle)
        self.stop_btn.setEnabled(running)
        for w in (self.current_spin, self.preset_combo, self.cutoff_spin,
                  self.timeout_hours_spin, self.timeout_mins_spin, self.standard_btn):
            w.setEnabled(not running)
        self.start_btn.setToolTip("" if self._connected else "Connect to a BD380 first")
