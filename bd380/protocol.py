"""BD380 BLE frame encode/decode.

Protocol reverse-engineered from PacketLogger captures of the SkyCharger iOS app.

Frame format (variable length):
    byte 0       : 0x0F (header)
    byte 1       : total frame length (including header, length, cmd, payload, checksum)
    byte 2       : command code
    bytes 3..n-1 : payload
    byte n       : checksum = sum(bytes[0:n]) & 0xFF

The app polls the device every ~1 s by sending cmd 0x71; the device responds with
a 34-byte status frame containing voltage, current, capacity, etc.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

HEADER = 0x0F


class ProtocolError(ValueError):
    """Raised when a frame fails structural or checksum validation."""


def checksum(data: bytes) -> int:
    """BD380 checksum: sum of all bytes mod 256."""
    return sum(data) & 0xFF


class Cmd(IntEnum):
    """Known BD380 command codes."""
    POLL_STATUS = 0x71      # Request/response: current state
    START_DISCHARGE = 0x70  # Start a discharge
    STOP = 0xFE             # Stop discharge
    SETTINGS = 0x74         # Device settings
    UNKNOWN_65 = 0x65       # Sent early in connection
    FIRMWARE = 0x57         # Firmware info (0x13 0x57 variant)


class State(IntEnum):
    """Device state field values."""
    IDLE = 0x02
    DISCHARGING = 0x01


def encode(cmd: int, payload: bytes = b"") -> bytes:
    """Build a variable-length frame: header + len + cmd + payload + checksum."""
    if not 0 <= cmd <= 0xFF:
        raise ValueError(f"cmd out of range: {cmd}")
    frame_len = 1 + 1 + 1 + len(payload) + 1  # header + len + cmd + payload + checksum
    if frame_len > 255:
        raise ValueError(f"frame too long: {frame_len}")
    body = bytearray(frame_len)
    body[0] = HEADER
    body[1] = frame_len
    body[2] = cmd
    body[3 : 3 + len(payload)] = payload
    body[-1] = checksum(body[:-1])
    return bytes(body)


def encode_poll() -> bytes:
    """Build the status poll command the app sends every second.

    The app sends exactly: 0F 04 71 00 00 71
    The checksum (0x71) doesn't match sum-mod-256 (which would be 0x84).
    It appears to just be the command byte. Hardcode the exact captured sequence.
    """
    return bytes.fromhex("0f04710000") + bytes([0x71])


def encode_start_discharge(current_A: float = 1.5, cutoff_V: float = 10.5) -> bytes:
    """Build the start discharge command.

    From PacketLogger captures (16 bytes each):
        2.5A: 0F 0E 70 00 00 00 69 00 00 38 40 00 19 00 00 6A

    Frame layout (16 bytes total):
        [0]      : 0x0F header
        [1]      : 0x0E length (total - 2 = 14)
        [2]      : 0x70 command (START_DISCHARGE)
        [3:5]    : 0x0000 (unknown)
        [5:7]    : cutoff voltage (big-endian, 0.1V units) e.g. 0x0069 = 10.5V
        [7:9]    : 0x0000 (unknown)
        [9:11]   : 0x3840 (unknown constant)
        [11]     : 0x00 (unknown)
        [12]     : current setpoint (0.1A units) e.g. 0x0F = 1.5A, 0x19 = 2.5A
        [13:15]  : 0x0000 (unknown)
        [15]     : checksum

    Checksum algorithm for cmd 0x70: (sum_of_bytes - 0x1D) & 0xFF
    """
    cutoff_raw = int(cutoff_V * 10)
    current_raw = int(current_A * 10)

    # Build frame: 16 bytes total
    frame = bytearray(16)
    frame[0] = HEADER
    frame[1] = 0x0E  # length field (total - 2 = 14)
    frame[2] = Cmd.START_DISCHARGE
    frame[3:5] = b'\x00\x00'  # unknown
    frame[5] = (cutoff_raw >> 8) & 0xFF
    frame[6] = cutoff_raw & 0xFF
    frame[7:9] = b'\x00\x00'  # unknown
    frame[9:11] = b'\x38\x40'  # unknown constant
    frame[11] = 0x00  # unknown
    frame[12] = current_raw & 0xFF
    frame[13:15] = b'\x00\x00'  # unknown
    # frame[15] = checksum

    # Checksum for start discharge: (sum - 0x1D) & 0xFF
    frame[15] = (sum(frame[:15]) - 0x1D) & 0xFF

    return bytes(frame)


def encode_stop() -> bytes:
    """Build the stop command.

    From PacketLogger capture:
        0F 03 FE 01 FF

    The length field (0x03) and checksum (0xFF = cmd byte) don't follow
    the standard pattern. Hardcode the exact captured bytes.
    """
    return bytes.fromhex('0f03fe01ff')


@dataclass(frozen=True)
class Frame:
    """A decoded raw frame. Semantics of ``payload`` depend on ``cmd``."""

    cmd: int
    payload: bytes
    raw: bytes

    @classmethod
    def parse(cls, data: bytes, *, strict: bool = True) -> "Frame":
        if len(data) < 4:
            raise ProtocolError(f"frame too short: {len(data)} bytes")
        if data[0] != HEADER:
            raise ProtocolError(f"bad header: 0x{data[0]:02X}")
        # len field = total frame length minus 2 (header + len byte itself)
        declared_len = data[1]
        expected_total = declared_len + 2
        if len(data) != expected_total:
            raise ProtocolError(f"length mismatch: declared {declared_len} (+2={expected_total}), got {len(data)}")
        # Note: checksum validation is skipped for now as the algorithm varies by command
        return cls(cmd=data[2], payload=bytes(data[3:-1]), raw=bytes(data))


@dataclass
class Sample:
    """One decoded measurement from a status response."""

    t: float  # seconds since session start
    state: int = 0  # State enum value
    voltage_mV: int = 0
    current_mA: int = 0
    capacity_mAh: int = 0
    energy_mWh: int = 0
    temp_C: int = 0
    resistance_mOhm: int = 0
    elapsed_s: int = 0
    cutoff_V: float = 0.0
    setpoint_A: float = 0.0
    raw_hex: str = ""


def decode_status(frame: Frame, t: float) -> Sample:
    """Decode a cmd=0x71 status response into a Sample.

    Status frame layout (36 bytes total, payload is 32 bytes):
    Payload offsets (0-indexed from payload start, which is byte 3 of full frame):
        [0]      : ? (always 0x00)
        [1]      : state (0x01 = discharging, 0x02 = idle)
        [2:4]    : ? (always 0x0000)
        [4:6]    : setpoint current (big-endian, units 0.1 A) e.g. 0x000F = 1.5 A
        [6:8]    : cutoff voltage (big-endian, units 0.1 V) e.g. 0x0069 = 10.5 V
        [8:10]   : ? (always 0x0000)
        [10:12]  : ? (often 0x3840)
        [12:14]  : voltage (big-endian, units 0.01 V) e.g. 0x04D7 = 1239 = 12.39 V
        [14:16]  : current (big-endian, mA) e.g. 0x0095 = 149 mA
        [16:18]  : capacity (big-endian, mAh)
        [18:20]  : ? (0x0000 when idle)
        [20:22]  : resistance (big-endian, mΩ)? (0x383B = 14395 seems high, maybe 0.1 mΩ?)
        [22]     : temperature (°C)
        [23]     : temperature decimal or second sensor?
        [24:26]  : ?
        [26:28]  : ?
        [28:30]  : elapsed time (big-endian, seconds)
        [30:32]  : energy (big-endian, mWh)
    """
    p = frame.payload
    if len(p) < 32:
        # Short or ack frame, return minimal sample
        return Sample(t=t, raw_hex=frame.raw.hex())

    def u16be(offset: int) -> int:
        return (p[offset] << 8) | p[offset + 1]

    state = p[1]
    setpoint_raw = u16be(3)   # 0.1 A units -> [3:5] = 0x000F = 15 = 1.5A
    cutoff_raw = u16be(6)     # 0.1 V units -> [6:8] = 0x0069 = 105 = 10.5V
    voltage_raw = u16be(12)   # 0.01 V units -> [12:14] = 0x04D7 = 1239 = 12.39V
    current_raw = u16be(14)   # 10mA units -> [14:16] e.g. 0x0096 = 150 = 1.5A
    capacity_raw = u16be(16)  # mAh -> [16:18]
    resistance_raw = u16be(20)  # mΩ -> [20:22]
    temp = p[22]              # °C -> [22]
    elapsed_raw = u16be(28)   # seconds -> [28:30]
    energy_raw = u16be(30)    # mWh -> [30:32]

    return Sample(
        t=t,
        state=state,
        voltage_mV=voltage_raw * 10,  # 0.01V -> mV
        current_mA=current_raw * 10,  # 10mA units -> mA
        capacity_mAh=capacity_raw,
        energy_mWh=energy_raw,
        temp_C=temp,
        resistance_mOhm=resistance_raw,
        elapsed_s=elapsed_raw,
        cutoff_V=cutoff_raw / 10.0,
        setpoint_A=setpoint_raw / 10.0,
        raw_hex=frame.raw.hex(),
    )


def decode_sample(frame: Frame, t: float) -> Sample:
    """Decode any frame into a Sample (dispatches by command)."""
    if frame.cmd == Cmd.POLL_STATUS and len(frame.payload) >= 30:
        return decode_status(frame, t)
    # Unknown or short frame
    return Sample(t=t, raw_hex=frame.raw.hex())
