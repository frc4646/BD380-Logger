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
MAX_CURRENT_RAW = 0xFF  # current setpoint is one byte of 0.1 A: 25.5 A max over BLE
MAX_CURRENT_A = MAX_CURRENT_RAW / 10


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


def encode_start_discharge(
    current_A: float = 1.5,
    cutoff_V: float = 10.5,
    timeout_s: int = 14400,
) -> bytes:
    """Build the start discharge command.

    From PacketLogger captures (16 bytes each):
        2.5A: 0F 0E 70 00 00 00 69 00 00 38 40 00 19 00 00 6A

    Frame layout (16 bytes total):
        [0]      : 0x0F header
        [1]      : 0x0E length (total - 2 = 14)
        [2]      : 0x70 command (START_DISCHARGE)
        [3:5]    : 0x0000 (unknown/reserved)
        [5:7]    : cutoff voltage (big-endian, 0.1V units) e.g. 0x0069 = 10.5V
        [7:9]    : 0x0000 (unknown/reserved)
        [9:11]   : timeout (big-endian, seconds) e.g. 0x3840 = 14400s = 4 hours
        [11]     : 0x00 (unknown/reserved, possibly mode byte?)
        [12]     : current setpoint (0.1A units) e.g. 0x0F = 1.5A, 0x19 = 2.5A
        [13:15]  : 0x0000 (unknown/reserved)
        [15]     : checksum

    Args:
        current_A: Discharge current in amps (0.1-25.5A range)
        cutoff_V: Cutoff voltage in volts
        timeout_s: Discharge timeout in seconds (default 14400 = 4 hours, max 65535)

    Checksum algorithm for cmd 0x70: (sum_of_bytes - 0x1D) & 0xFF
    """
    cutoff_raw = round(cutoff_V * 10)
    current_raw = round(current_A * 10)  # round, not int: int(2.3 * 10) is 22
    if not 1 <= current_raw <= MAX_CURRENT_RAW:
        # The setpoint is one byte; anything larger would silently wrap (30 A → 4.4 A).
        raise ValueError(
            f"Discharge current {current_A} A is outside 0.1–{MAX_CURRENT_A} A"
        )
    timeout_raw = min(max(0, timeout_s), 65535)  # clamp to u16 range

    # Build frame: 16 bytes total
    frame = bytearray(16)
    frame[0] = HEADER
    frame[1] = 0x0E  # length field (total - 2 = 14)
    frame[2] = Cmd.START_DISCHARGE
    frame[3:5] = b'\x00\x00'  # unknown/reserved
    frame[5] = (cutoff_raw >> 8) & 0xFF
    frame[6] = cutoff_raw & 0xFF
    frame[7:9] = b'\x00\x00'  # unknown/reserved
    frame[9] = (timeout_raw >> 8) & 0xFF
    frame[10] = timeout_raw & 0xFF
    frame[11] = 0x00  # unknown/reserved (mode byte?)
    frame[12] = current_raw & 0xFF
    frame[13:15] = b'\x00\x00'  # unknown/reserved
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
    temp_C: int = 0  # device internal temperature
    temp_ext_C: int = 0  # external probe temperature
    resistance_mOhm: int = 0
    elapsed_s: int = 0
    cutoff_V: float = 0.0
    setpoint_A: float = 0.0
    raw_hex: str = ""


def decode_status(frame: Frame, t: float) -> Sample:
    """Decode a cmd=0x71 status response into a Sample.

    Status frame layout (36 bytes total, payload is 32 bytes):
    Verified against BD380 display + app screenshots with ground truth values.

    Payload offsets (0-indexed from payload start, which is byte 3 of full frame):
        [0]      : ? (always 0x00)
        [1]      : state (0x01 = discharging, 0x02 = idle)
        [2:4]    : ? (always 0x0000)
        [4]      : setpoint current (SINGLE BYTE, 0.1A units) e.g. 0x14 = 20 = 2.0A
        [5]      : ? (always 0x00)
        [6:8]    : cutoff voltage (big-endian, 0.1V units) e.g. 0x006E = 110 = 11.0V
        [8:10]   : ? (always 0x0000)
        [10:12]  : ? (constant 0x3840 = 14400 = 4 hours in seconds)
        [12:14]  : voltage (big-endian, 0.01V units) e.g. 0x04C0 = 1216 = 12.16V
        [14:16]  : current (big-endian, 10mA units) e.g. 0x00C7 = 199 = 1.99A
        [16:18]  : ? (unknown, decreases over time)
        [18:20]  : ? (always 0x0000)
        [20:22]  : countdown timer (big-endian, seconds remaining)
        [22]     : external temperature (°C) - probe
        [23]     : internal temperature (°C) - device
        [24:26]  : energy (big-endian, 0.1Wh units) e.g. 0x0001 = 0.1Wh
        [26:28]  : ? (always 0x0000)
        [28:30]  : capacity (big-endian, mAh)
        [30:32]  : internal resistance (big-endian, mΩ)
    """
    p = frame.payload
    if len(p) < 32:
        # Short or ack frame, return minimal sample
        return Sample(t=t, raw_hex=frame.raw.hex())

    def u16be(offset: int) -> int:
        return (p[offset] << 8) | p[offset + 1]

    state = p[1]
    setpoint_raw = p[4]       # 0.1 A units, SINGLE BYTE at [4]
    cutoff_raw = u16be(6)     # 0.1 V units -> [6:8]
    voltage_raw = u16be(12)   # 0.01 V units -> [12:14]
    current_raw = u16be(14)   # 10mA units -> [14:16]
    # Note: [16:18] is unknown (decreases over time), NOT capacity
    # Note: [20:22] is countdown timer (seconds remaining)
    temp_ext = p[22]          # °C -> [22] external temp (probe)
    temp_int = p[23]          # °C -> [23] internal temp (device)
    energy_raw = u16be(24)    # 0.1Wh units -> [24:26]
    capacity_raw = u16be(28)  # mAh -> [28:30]
    resistance_raw = u16be(30)  # mΩ -> [30:32]

    # Calculate elapsed from countdown timer (initial 14400s - remaining)
    timer_remaining = u16be(20)
    elapsed_s = 14400 - timer_remaining if timer_remaining <= 14400 else 0

    return Sample(
        t=t,
        state=state,
        voltage_mV=voltage_raw * 10,  # 0.01V -> mV
        current_mA=current_raw * 10,  # 10mA units -> mA
        capacity_mAh=capacity_raw,
        energy_mWh=energy_raw * 100,  # 0.1Wh -> mWh
        temp_C=temp_int,              # use internal temp (device)
        temp_ext_C=temp_ext,
        resistance_mOhm=resistance_raw,
        elapsed_s=elapsed_s,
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
