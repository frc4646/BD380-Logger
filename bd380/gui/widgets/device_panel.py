"""Compact device connection bar (lives in the main toolbar)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QWidget

if TYPE_CHECKING:
    from bd380.transport import Discovered

from ..config import get_last_device, get_setting, set_setting
from ..models.app_state import ConnectionState

_STATUS = {
    ConnectionState.DISCONNECTED: ("Disconnected", "#888888"),
    ConnectionState.CONNECTING: ("Connecting…", "#f39c12"),
    ConnectionState.CONNECTED: ("Connected", "#27ae60"),
    ConnectionState.DISCONNECTING: ("Disconnecting…", "#f39c12"),
}


class DevicePanel(QWidget):
    """Scan, pick and connect to a BD380.

    The connect-on-launch and auto-reconnect options are exposed as checkable
    ``QAction``s so the main window can put them in a menu.
    """

    scan_clicked = Signal()
    connect_clicked = Signal()
    disconnect_clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._devices: list[Discovered] = []
        self._state = ConnectionState.DISCONNECTED
        self._scanning = False
        self._setup_ui()
        self._load_last_device()
        self.set_connection_state(ConnectionState.DISCONNECTED)

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.status_dot = QLabel("●")
        self.status_label = QLabel()
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(220)
        self.device_combo.setPlaceholderText("No device — click Scan")
        self.scan_btn = QPushButton("Scan")
        self.scan_btn.setToolTip("Search for BD380s nearby")
        self.scan_btn.clicked.connect(self.scan_clicked)
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self._on_connect_btn)

        layout.addWidget(self.status_dot)
        layout.addWidget(self.status_label)
        layout.addSpacing(8)
        layout.addWidget(self.device_combo)
        layout.addWidget(self.scan_btn)
        layout.addWidget(self.connect_btn)

        self.device_combo.currentIndexChanged.connect(lambda _i: self._refresh_buttons())

        self.auto_connect_action = QAction("Connect on Launch", self, checkable=True)
        self.auto_connect_action.setToolTip("Connect to the last used device when the app starts")
        self.auto_connect_action.setChecked(bool(get_setting("auto_connect", True)))
        self.auto_connect_action.toggled.connect(lambda on: set_setting("auto_connect", on))

        self.auto_reconnect_action = QAction("Auto-Reconnect", self, checkable=True)
        self.auto_reconnect_action.setToolTip("Reconnect automatically if the link drops")
        self.auto_reconnect_action.setChecked(bool(get_setting("auto_reconnect", True)))
        self.auto_reconnect_action.toggled.connect(lambda on: set_setting("auto_reconnect", on))

    def _on_connect_btn(self) -> None:
        if self._state == ConnectionState.CONNECTED:
            self.disconnect_clicked.emit()
        else:
            self.connect_clicked.emit()

    def update_devices(self, devices: list[Discovered]) -> None:
        """Fill the dropdown with scan results, preferring '#Discharger…' devices."""
        self._devices = devices
        self.device_combo.clear()
        preferred = -1
        for i, d in enumerate(devices):
            name = d.name or "Unknown"
            rssi = f"{d.rssi} dBm" if d.rssi else "?"
            self.device_combo.addItem(f"{name} ({rssi})", d.address)
            if preferred < 0 and name.startswith("#Discharger"):
                preferred = i
        if devices:
            self.device_combo.setCurrentIndex(max(preferred, 0))

    def _load_last_device(self) -> None:
        last = get_last_device()
        if last:
            address, name = last
            self.device_combo.addItem(f"{name} (saved)", address)
            self.device_combo.setCurrentIndex(0)

    @property
    def selected_device_address(self) -> str | None:
        idx = self.device_combo.currentIndex()
        return self.device_combo.itemData(idx) if idx >= 0 else None

    @property
    def selected_device_name(self) -> str | None:
        idx = self.device_combo.currentIndex()
        if idx < 0:
            return None
        text = self.device_combo.itemText(idx)
        return text.rsplit(" (", 1)[0] if " (" in text else text

    @property
    def auto_connect_enabled(self) -> bool:
        return self.auto_connect_action.isChecked()

    @property
    def auto_reconnect_enabled(self) -> bool:
        return self.auto_reconnect_action.isChecked()

    def set_scanning(self, scanning: bool) -> None:
        self._scanning = scanning
        self.scan_btn.setText("Scanning…" if scanning else "Scan")
        self._refresh_buttons()

    def set_connection_state(self, state: ConnectionState) -> None:
        self._state = state
        text, color = _STATUS[state]
        self.status_label.setText(text)
        self.status_dot.setStyleSheet(f"color: {color}; font-size: 16px;")
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        state = self._state
        idle = state == ConnectionState.DISCONNECTED
        self.scan_btn.setEnabled(idle and not self._scanning)
        self.device_combo.setEnabled(idle)
        self.connect_btn.setText("Disconnect" if state == ConnectionState.CONNECTED else "Connect")
        self.connect_btn.setEnabled(
            state == ConnectionState.CONNECTED
            or (idle and self.device_combo.currentIndex() >= 0)
        )
