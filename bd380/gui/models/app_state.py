"""Central application state with Qt signal notifications."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

if TYPE_CHECKING:
    from bd380.protocol import Sample
    from bd380.transport import Discovered


class ConnectionState(Enum):
    """BLE connection state."""

    DISCONNECTED = auto()
    CONNECTING = auto()
    CONNECTED = auto()
    DISCONNECTING = auto()


class DeviceState(Enum):
    """Device operational state."""

    UNKNOWN = auto()
    IDLE = auto()
    DISCHARGING = auto()
    COMPLETE = auto()  # Discharge finished (cutoff reached)


@dataclass
class DischargeSettings:
    """Discharge configuration."""

    current_A: float = 1.5
    cutoff_V: float = 10.5
    timeout_s: int = 14400  # 4 hours default


class AppState(QObject):
    """Central application state with Qt signal notifications."""

    # Signals for state changes
    connection_state_changed = Signal(object)  # ConnectionState
    device_state_changed = Signal(object)  # DeviceState
    sample_received = Signal(object)  # Sample
    devices_updated = Signal(list)  # list[Discovered]
    error_occurred = Signal(str)
    recording_state_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self._connection_state = ConnectionState.DISCONNECTED
        self._device_state = DeviceState.UNKNOWN
        self._current_device_address: str | None = None
        self._discovered_devices: list[Discovered] = []
        self._latest_sample: Sample | None = None
        self._is_recording: bool = False
        self._discharge_settings = DischargeSettings()

    @property
    def connection_state(self) -> ConnectionState:
        return self._connection_state

    @connection_state.setter
    def connection_state(self, value: ConnectionState) -> None:
        if self._connection_state != value:
            self._connection_state = value
            self.connection_state_changed.emit(value)

    @property
    def device_state(self) -> DeviceState:
        return self._device_state

    @device_state.setter
    def device_state(self, value: DeviceState) -> None:
        if self._device_state != value:
            self._device_state = value
            self.device_state_changed.emit(value)

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    @is_recording.setter
    def is_recording(self, value: bool) -> None:
        if self._is_recording != value:
            self._is_recording = value
            self.recording_state_changed.emit(value)

    @property
    def discharge_settings(self) -> DischargeSettings:
        return self._discharge_settings

    @property
    def current_device_address(self) -> str | None:
        return self._current_device_address

    @current_device_address.setter
    def current_device_address(self, value: str | None) -> None:
        self._current_device_address = value

    def update_sample(self, sample: Sample) -> None:
        """Update latest sample and emit signal."""
        self._latest_sample = sample
        # Update device state from sample
        if sample.state == 1:  # DISCHARGING
            self.device_state = DeviceState.DISCHARGING
        elif sample.state == 2:  # IDLE
            self.device_state = DeviceState.IDLE
        elif sample.state == 3:  # COMPLETE (cutoff reached)
            self.device_state = DeviceState.COMPLETE
        self.sample_received.emit(sample)
