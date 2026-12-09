"""Central application state with Qt signal notifications."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

if TYPE_CHECKING:
    from bd380.protocol import Sample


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
    """Connection and device state, with change signals."""

    connection_state_changed = Signal(object)  # ConnectionState
    device_state_changed = Signal(object)  # DeviceState

    def __init__(self) -> None:
        super().__init__()
        self._connection_state = ConnectionState.DISCONNECTED
        self._device_state = DeviceState.UNKNOWN
        self.current_device_address: str | None = None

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

    def update_sample(self, sample: Sample) -> None:
        """Track the device state reported by a sample."""
        self.device_state = {
            1: DeviceState.DISCHARGING,
            2: DeviceState.IDLE,
            3: DeviceState.COMPLETE,
        }.get(sample.state, self.device_state)
