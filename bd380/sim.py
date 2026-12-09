"""Simulated BD380 for development and testing without hardware.

The simulator sits at the transport layer: ``SimTransport`` has the same
interface as ``transport.Transport`` and answers the real command frames with
real-format status frames. Everything above it (``BD380``, the protocol
decoder, the session recorder, the GUI) runs unmodified.

Device state lives in a ``SimDevice`` that outlives any one connection, so a
dropped link followed by a reconnect resumes the same discharge — just like
the real unit, which keeps discharging when BLE goes away.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .protocol import HEADER, Cmd, State, encode
from .transport import Discovered

SIM_ADDRESS = "SIM-BD380"
SIM_NAME = "#Discharger-SIM"

NotifyHandler = Callable[[bytes], Awaitable[None] | None]


@dataclass
class SimConfig:
    """Knobs for the simulated device and battery."""

    speed: float = 60.0  # device-seconds per wall-second
    nominal_Ah: float = 18.0
    health: float = 0.92  # usable fraction of nominal capacity
    r_int_mOhm: int = 18
    ambient_C: int = 22
    drop_at_s: int | None = None  # device elapsed_s at which the link drops
    drop_for_s: float = 10.0  # wall seconds the link stays down


class SimDevice:
    """Physics + state machine for one simulated BD380 with an SLA battery."""

    def __init__(self, config: SimConfig | None = None, clock: Callable[[], float] = time.monotonic):
        self.config = config or SimConfig()
        self._clock = clock
        self._last = clock()
        self.state = State.IDLE
        self.setpoint_A = 1.5
        self.cutoff_V = 10.5
        self.timeout_s = 14400
        self.elapsed_s = 0.0
        self.capacity_Ah = 0.0
        self.energy_Wh = 0.0
        self.temp_C = self.config.ambient_C
        self._drained_Ah = 0.0  # total drawn from the battery (survives restarts)
        self._link_down_until = 0.0
        self._dropped = False
        self._runs = 0

    # --- physics ---

    def _ocv(self) -> float:
        """Open-circuit voltage of a 12 V SLA as a function of state of charge."""
        usable = self.config.nominal_Ah * self.config.health
        soc = 1.0 - self._drained_Ah / usable
        return 11.9 + 0.85 * soc - 1.2 * math.exp(-12.0 * soc)

    @property
    def current_A(self) -> float:
        return self.setpoint_A if self.state == State.DISCHARGING else 0.0

    @property
    def voltage_V(self) -> float:
        return self._ocv() - self.current_A * self.config.r_int_mOhm / 1000.0

    def advance(self) -> None:
        """Integrate up to the current wall time."""
        now = self._clock()
        dt_wall = max(0.0, now - self._last)
        self._last = now
        if self.state != State.DISCHARGING:
            self.temp_C = max(self.config.ambient_C, self.temp_C - 1)
            return

        dt = dt_wall * self.config.speed
        # Integrate in ≤1 s device steps so cutoff/timeout land accurately.
        while dt > 0 and self.state == State.DISCHARGING:
            step = min(1.0, dt, self.timeout_s - self.elapsed_s)
            dt -= step
            i = self.current_A
            v = self.voltage_V
            self.elapsed_s += step
            self.capacity_Ah += i * step / 3600.0
            self._drained_Ah += i * step / 3600.0
            self.energy_Wh += v * i * step / 3600.0
            self.temp_C = self.config.ambient_C + min(15, int(self.elapsed_s / 600 * i))

            if self.voltage_V <= self.cutoff_V or self.elapsed_s >= self.timeout_s:
                self.state = State.IDLE
                break

        drop_at = self.config.drop_at_s
        if drop_at is not None and not self._dropped and self.elapsed_s >= drop_at:
            self._dropped = True
            self._link_down_until = now + self.config.drop_for_s

    def link_up(self) -> bool:
        self.advance()
        return self._clock() >= self._link_down_until

    # --- commands ---

    def start(self, current_A: float, cutoff_V: float, timeout_s: int) -> None:
        self.advance()
        # Each new run starts on a freshly charged battery that has aged a little,
        # so back-to-back runs give realistic run-to-run comparisons.
        if self._runs:
            self.config.health *= 0.99
            self.config.r_int_mOhm += 1
        self._runs += 1
        self._drained_Ah = 0.0
        self.setpoint_A = current_A
        self.cutoff_V = cutoff_V
        self.timeout_s = timeout_s
        self.elapsed_s = 0.0
        self.capacity_Ah = 0.0
        self.energy_Wh = 0.0
        self._dropped = False
        self.state = State.DISCHARGING

    def stop(self) -> None:
        self.advance()
        self.state = State.IDLE

    def status_frame(self) -> bytes:
        """Build a 36-byte 0x71 status frame in the real device's layout."""
        self.advance()
        p = bytearray(32)
        p[1] = int(self.state)
        p[4] = int(round(self.setpoint_A * 10)) & 0xFF
        _put16(p, 6, int(round(self.cutoff_V * 10)))
        _put16(p, 10, self.timeout_s)
        _put16(p, 12, int(round(self.voltage_V * 100)))
        _put16(p, 14, int(round(self.current_A * 100)))
        _put16(p, 20, max(0, self.timeout_s - int(self.elapsed_s)))
        p[22] = self.config.ambient_C
        p[23] = self.temp_C
        _put16(p, 24, int(self.energy_Wh * 10))
        _put16(p, 28, int(self.capacity_Ah * 1000))
        _put16(p, 30, self.config.r_int_mOhm)
        frame = bytearray([HEADER, len(p) + 2, Cmd.POLL_STATUS]) + p
        frame.append(sum(frame) & 0xFF)
        return bytes(frame)

    def handle(self, data: bytes) -> bytes | None:
        """Respond to one command frame from the host."""
        if len(data) < 3:
            return None
        cmd = data[2]
        if cmd == Cmd.POLL_STATUS:
            return self.status_frame()
        if cmd == Cmd.START_DISCHARGE and len(data) >= 13:
            cutoff_V = ((data[5] << 8) | data[6]) / 10.0
            timeout_s = (data[9] << 8) | data[10]
            current_A = data[12] / 10.0
            self.start(current_A, cutoff_V, timeout_s)
            return encode(Cmd.START_DISCHARGE, b"\x00")
        if cmd == Cmd.STOP:
            self.stop()
            return encode(Cmd.STOP, b"\x01")
        # Init sequence (firmware, 0x65, settings): short ack.
        return encode(cmd, b"\x00")


def _put16(buf: bytearray, offset: int, value: int) -> None:
    value = max(0, min(0xFFFF, value))
    buf[offset] = (value >> 8) & 0xFF
    buf[offset + 1] = value & 0xFF


class SimTransport:
    """Drop-in replacement for ``transport.Transport`` backed by a ``SimDevice``."""

    def __init__(self, device: SimDevice):
        self.device = device
        self._handler: NotifyHandler | None = None

    async def __aenter__(self) -> "SimTransport":
        if not self.device.link_up():
            raise ConnectionError("Simulated BD380 is out of range")
        await asyncio.sleep(0.05)
        return self

    async def __aexit__(self, *exc) -> None:
        self._handler = None

    async def subscribe(self, handler: NotifyHandler, char_uuid: str | None = None) -> None:
        self._handler = handler

    async def unsubscribe(self, char_uuid: str | None = None) -> None:
        self._handler = None

    async def write(self, data: bytes, char_uuid: str | None = None, *, response: bool = False) -> None:
        if not self.device.link_up():
            raise ConnectionError("Simulated link lost")
        reply = self.device.handle(bytes(data))
        if reply is not None and self._handler is not None:
            result = self._handler(reply)
            if asyncio.iscoroutine(result):
                await result


# --- process-wide simulator instance ---

_device: SimDevice | None = None


def configure(config: SimConfig) -> SimDevice:
    """Create (or replace) the process-wide simulated device."""
    global _device
    _device = SimDevice(config)
    return _device


def get_device() -> SimDevice:
    global _device
    if _device is None:
        _device = SimDevice()
    return _device


def transport_factory(address: str) -> SimTransport:
    """Factory compatible with ``BD380(address, transport_factory=...)``."""
    return SimTransport(get_device())


async def scan(timeout: float = 5.0) -> list[Discovered]:
    """Pretend scan that finds only the simulated device."""
    await asyncio.sleep(min(timeout, 0.5))
    return [Discovered(address=SIM_ADDRESS, name=SIM_NAME, rssi=-40, service_uuids=[])]
