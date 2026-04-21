"""Device connection panel widget."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

if TYPE_CHECKING:
    from bd380.transport import Discovered

from ..config import get_last_device
from ..models.app_state import ConnectionState


class DevicePanel(QGroupBox):
    """Panel for BLE device scanning and connection."""

    scan_clicked = Signal()
    connect_clicked = Signal()
    disconnect_clicked = Signal()

    def __init__(self) -> None:
        super().__init__("Device Connection")
        self._devices: list[Discovered] = []
        self._setup_ui()
        self._load_last_device()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # Scan row
        scan_row = QHBoxLayout()
        self.scan_btn = QPushButton("Scan")
        self.scan_btn.clicked.connect(self.scan_clicked)
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(200)
        self.device_combo.setPlaceholderText("Select device...")
        scan_row.addWidget(self.scan_btn)
        scan_row.addWidget(self.device_combo, stretch=1)

        # Connect row
        connect_row = QHBoxLayout()
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self.connect_clicked)
        self.connect_btn.setEnabled(False)
        self.disconnect_btn = QPushButton("Disconnect")
        self.disconnect_btn.clicked.connect(self.disconnect_clicked)
        self.disconnect_btn.setEnabled(False)
        connect_row.addWidget(self.connect_btn)
        connect_row.addWidget(self.disconnect_btn)

        # Status row with auto-reconnect checkbox
        status_row = QHBoxLayout()
        self.status_label = QLabel("Status: Disconnected")
        self.auto_reconnect_checkbox = QCheckBox("Auto-reconnect")
        self.auto_reconnect_checkbox.setChecked(True)
        self.auto_reconnect_checkbox.setToolTip("Automatically attempt to reconnect if connection is lost")
        status_row.addWidget(self.status_label)
        status_row.addStretch()
        status_row.addWidget(self.auto_reconnect_checkbox)

        layout.addLayout(scan_row)
        layout.addLayout(connect_row)
        layout.addLayout(status_row)

        # Enable connect button when device is selected
        self.device_combo.currentIndexChanged.connect(self._on_device_selected)

    def _on_device_selected(self, index: int) -> None:
        self.connect_btn.setEnabled(index >= 0)

    def update_devices(self, devices: list[Discovered]) -> None:
        """Update the device dropdown with scan results.

        Auto-selects devices starting with '#Discharger' if found.
        """
        self._devices = devices
        self.device_combo.clear()
        preferred_index = -1
        for i, d in enumerate(devices):
            name = d.name or "Unknown"
            rssi = f"{d.rssi} dBm" if d.rssi else "?"
            self.device_combo.addItem(f"{name} ({rssi})", d.address)
            # Auto-select devices starting with #Discharger
            if preferred_index < 0 and name.startswith("#Discharger"):
                preferred_index = i
        if devices:
            # Use preferred device if found, otherwise first device
            self.device_combo.setCurrentIndex(preferred_index if preferred_index >= 0 else 0)

    def _load_last_device(self) -> None:
        """Load last used device into the dropdown."""
        last = get_last_device()
        if last:
            address, name = last
            self.device_combo.addItem(f"{name} (saved)", address)
            self.device_combo.setCurrentIndex(0)

    @property
    def selected_device_address(self) -> str | None:
        """Get the BLE address of the currently selected device."""
        idx = self.device_combo.currentIndex()
        if idx >= 0:
            return self.device_combo.itemData(idx)
        return None

    @property
    def selected_device_name(self) -> str | None:
        """Get the name of the currently selected device."""
        idx = self.device_combo.currentIndex()
        if idx >= 0:
            # Extract name from combo text (remove rssi part)
            text = self.device_combo.itemText(idx)
            # Format is "Name (rssi)" - extract just the name
            if " (" in text:
                return text.rsplit(" (", 1)[0]
            return text
        return None

    @property
    def auto_reconnect_enabled(self) -> bool:
        """Check if auto-reconnect is enabled."""
        return self.auto_reconnect_checkbox.isChecked()

    def set_scanning(self, scanning: bool) -> None:
        """Update UI to reflect scanning state."""
        self.scan_btn.setEnabled(not scanning)
        self.scan_btn.setText("Scanning..." if scanning else "Scan")

    def set_connection_state(self, state: ConnectionState) -> None:
        """Update UI to reflect connection state."""
        if state == ConnectionState.DISCONNECTED:
            self.status_label.setText("Status: Disconnected")
            self.connect_btn.setEnabled(self.device_combo.currentIndex() >= 0)
            self.disconnect_btn.setEnabled(False)
            self.scan_btn.setEnabled(True)
            self.device_combo.setEnabled(True)
        elif state == ConnectionState.CONNECTING:
            self.status_label.setText("Status: Connecting...")
            self.connect_btn.setEnabled(False)
            self.disconnect_btn.setEnabled(False)
            self.scan_btn.setEnabled(False)
            self.device_combo.setEnabled(False)
        elif state == ConnectionState.CONNECTED:
            self.status_label.setText("Status: Connected")
            self.connect_btn.setEnabled(False)
            self.disconnect_btn.setEnabled(True)
            self.scan_btn.setEnabled(False)
            self.device_combo.setEnabled(False)
        elif state == ConnectionState.DISCONNECTING:
            self.status_label.setText("Status: Disconnecting...")
            self.connect_btn.setEnabled(False)
            self.disconnect_btn.setEnabled(False)
