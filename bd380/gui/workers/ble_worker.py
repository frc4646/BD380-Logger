"""BLE worker that bridges async device operations with Qt signals."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

from bd380.device import BD380
from bd380.transport import scan

if TYPE_CHECKING:
    from bd380.transport import Discovered


class BLEWorker(QObject):
    """Manages BLE operations and emits Qt signals for state updates.

    All public methods are coroutines that should be called via asyncio.create_task().
    Signals are emitted on state changes and can be connected to UI widgets.
    """

    # Signals (thread-safe delivery to main thread)
    scan_started = Signal()
    scan_complete = Signal(list)  # list[Discovered]
    connecting = Signal()
    connected = Signal()
    disconnected = Signal()
    connect_failed = Signal()  # A connect/reconnect attempt failed
    connection_lost = Signal()  # Unexpected disconnection (can reconnect)
    sample_received = Signal(object)  # Sample
    error = Signal(str)

    def __init__(self, sim: bool = False) -> None:
        super().__init__()
        self._sim = sim
        self._device: BD380 | None = None
        self._poll_task: asyncio.Task | None = None
        self._last_address: str | None = None
        self._consecutive_errors = 0
        self._max_consecutive_errors = 5

    @property
    def is_connected(self) -> bool:
        return self._device is not None

    async def scan_devices(self, timeout: float = 5.0) -> list[Discovered]:
        """Scan for BLE devices.

        Emits scan_started at start and scan_complete with results.
        """
        self.scan_started.emit()
        try:
            if self._sim:
                from bd380 import sim

                devices = await sim.scan(timeout=timeout)
            else:
                devices = await scan(timeout=timeout)
            self.scan_complete.emit(devices)
            return devices
        except Exception as e:
            self.error.emit(f"Scan failed: {e}")
            self.scan_complete.emit([])
            return []

    @property
    def last_address(self) -> str | None:
        """Last connected device address (for reconnection)."""
        return self._last_address

    async def connect(self, address: str) -> bool:
        """Connect to a BD380 device.

        Emits connecting at start, connected on success, error on failure.
        """
        self.connecting.emit()
        try:
            if self._sim:
                from bd380 import sim

                self._device = BD380(address, transport_factory=sim.transport_factory)
            else:
                self._device = BD380(address)
            await self._device.__aenter__()
            await self._device.init()
            self._last_address = address
            self._consecutive_errors = 0
            self.connected.emit()
            return True
        except Exception as e:
            self._device = None
            self.error.emit(f"Connection failed: {e}")
            # Not `disconnected`: a failed (re)connect attempt must not end a recording.
            self.connect_failed.emit()
            return False

    async def reconnect(self) -> bool:
        """Reconnect to the last connected device.

        Emits connecting at start, connected on success.
        Returns False if no previous address or connection fails.
        """
        if self._last_address is None:
            self.error.emit("No previous device to reconnect to")
            return False
        return await self.connect(self._last_address)

    async def disconnect(self) -> None:
        """Disconnect from current device.

        Stops polling first, then disconnects. Emits disconnected.
        """
        await self.stop_polling()
        if self._device:
            try:
                await self._device.__aexit__(None, None, None)
            except Exception:
                pass
            self._device = None
        self.disconnected.emit()

    async def start_polling(self, interval: float = 1.0) -> None:
        """Start continuous polling loop.

        Emits sample_received for each sample.
        """
        if self._poll_task is not None:
            return
        self._poll_task = asyncio.create_task(self._poll_loop(interval))

    async def stop_polling(self) -> None:
        """Stop the polling loop."""
        if self._poll_task:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None

    async def _poll_loop(self, interval: float) -> None:
        """Internal polling loop."""
        while True:
            if self._device is None:
                break
            try:
                sample = await self._device.poll()
                self._consecutive_errors = 0  # Reset on success
                self.sample_received.emit(sample)
            except asyncio.TimeoutError:
                self._consecutive_errors += 1
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self._consecutive_errors += 1
                self.error.emit(f"Poll error: {e}")

            # Check for connection loss
            if self._consecutive_errors >= self._max_consecutive_errors:
                self.error.emit("Connection lost (too many consecutive errors)")
                # Clean up device but keep last_address for reconnection
                if self._device:
                    try:
                        await self._device.__aexit__(None, None, None)
                    except Exception:
                        pass
                    self._device = None
                self._poll_task = None
                self._consecutive_errors = 0
                self.connection_lost.emit()
                return

            await asyncio.sleep(interval)

    async def start_discharge(
        self, current_A: float, cutoff_V: float, timeout_s: int = 14400
    ) -> bool:
        """Start a discharge with the given settings.

        Returns True if device acknowledged the command.
        """
        if self._device is None:
            self.error.emit("Not connected")
            return False
        try:
            result = await self._device.start_discharge(current_A, cutoff_V, timeout_s)
            if not result:
                self.error.emit("Device did not acknowledge start command")
            return result
        except Exception as e:
            self.error.emit(f"Start discharge failed: {e}")
            return False

    async def stop_discharge(self) -> bool:
        """Stop the current discharge.

        Returns True if device acknowledged the command.
        """
        if self._device is None:
            self.error.emit("Not connected")
            return False
        try:
            result = await self._device.stop_discharge()
            if not result:
                self.error.emit("Device did not acknowledge stop command")
            return result
        except Exception as e:
            self.error.emit(f"Stop discharge failed: {e}")
            return False
