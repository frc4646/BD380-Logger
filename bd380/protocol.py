"""BD380 BLE frame encode/decode.

The framing here is a working hypothesis borrowed from other SkyRC BLE
chargers (MC3000, etc.). It may be wrong for the BD380 — ``scripts/probe.py``
is how we validate it. Update ``docs/protocol.md`` as fields are pinned down.

Hypothesized frame layout (20 bytes, fixed):
    byte 0     : 0x0F (header)
    byte 1     : command code
    bytes 2-18 : payload
    byte 19    : checksum = sum(bytes[0:19]) & 0xFF
"""

from __future__ import annotations

from dataclasses import dataclass

HEADER = 0x0F
FRAME_LEN = 20


class ProtocolError(ValueError):
    """Raised when a frame fails structural or checksum validation."""


def checksum(data: bytes) -> int:
    """SkyRC-style checksum: sum of all bytes mod 256."""
    return sum(data) & 0xFF


def encode(cmd: int, payload: bytes = b"") -> bytes:
    """Build a 20-byte frame with the given command and payload (zero-padded)."""
    if not 0 <= cmd <= 0xFF:
        raise ValueError(f"cmd out of range: {cmd}")
    if len(payload) > FRAME_LEN - 3:
        raise ValueError(f"payload too long: {len(payload)} > {FRAME_LEN - 3}")
    body = bytearray(FRAME_LEN)
    body[0] = HEADER
    body[1] = cmd
    body[2 : 2 + len(payload)] = payload
    body[FRAME_LEN - 1] = checksum(body[: FRAME_LEN - 1])
    return bytes(body)


@dataclass(frozen=True)
class Frame:
    """A decoded raw frame. Semantics of ``payload`` depend on ``cmd``."""

    cmd: int
    payload: bytes
    raw: bytes

    @classmethod
    def parse(cls, data: bytes, *, strict: bool = True) -> "Frame":
        if len(data) != FRAME_LEN:
            raise ProtocolError(f"expected {FRAME_LEN} bytes, got {len(data)}")
        if data[0] != HEADER:
            raise ProtocolError(f"bad header: 0x{data[0]:02X}")
        expected = checksum(data[: FRAME_LEN - 1])
        if strict and data[FRAME_LEN - 1] != expected:
            raise ProtocolError(
                f"checksum mismatch: got 0x{data[FRAME_LEN - 1]:02X}, "
                f"expected 0x{expected:02X}"
            )
        return cls(cmd=data[1], payload=bytes(data[2 : FRAME_LEN - 1]), raw=bytes(data))


# Command codes carried over from the MC3000 protocol as first guesses.
# These will almost certainly differ on the BD380; confirm via probing.
class Cmd:
    READ_CHANNEL = 0x55
    READ_CURVE = 0x56
    READ_FIRMWARE = 0x57
    READ_BASIC = 0x61
    START = 0x05
    STOP = 0xFE


# Sample record produced by the decoder for downstream consumers (recorder, GUI).
@dataclass
class Sample:
    """One decoded measurement. Fields are ``None`` until the decoder knows
    which bytes they map to — the probe phase fills these in."""

    t: float  # seconds since session start
    channel: int | None = None
    voltage_mV: int | None = None
    current_mA: int | None = None
    capacity_mAh: int | None = None
    energy_mWh: int | None = None
    temp_C: float | None = None
    internal_mOhm: int | None = None
    raw_hex: str = ""


def decode_sample(frame: Frame, t: float) -> Sample:
    """Decode a channel-data frame into a Sample.

    Placeholder: byte offsets are unknown until Phase B. For now we stash the
    raw hex so the recorder can still write something useful.
    """
    return Sample(t=t, raw_hex=frame.raw.hex())
