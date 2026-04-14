"""Protocol codec tests.

These lock the framing invariants (header, length, checksum). Field-level
decode tests get added as we learn what the bytes mean — see
``docs/protocol.md``.
"""

from __future__ import annotations

import pytest

from bd380.protocol import FRAME_LEN, HEADER, Cmd, Frame, ProtocolError, checksum, encode


def test_checksum_sum_mod_256():
    assert checksum(b"\x0f\x55\x01") == (0x0F + 0x55 + 0x01)
    assert checksum(bytes([0xFF] * 4)) == (0xFF * 4) & 0xFF


def test_encode_length_and_header():
    frame = encode(Cmd.READ_CHANNEL, b"\x01")
    assert len(frame) == FRAME_LEN
    assert frame[0] == HEADER
    assert frame[1] == Cmd.READ_CHANNEL
    assert frame[2] == 0x01
    assert frame[-1] == checksum(frame[:-1])


def test_encode_rejects_oversized_payload():
    with pytest.raises(ValueError):
        encode(0x55, b"\x00" * (FRAME_LEN - 2))


def test_encode_rejects_bad_cmd():
    with pytest.raises(ValueError):
        encode(0x100)


def test_parse_round_trip():
    frame = encode(Cmd.READ_FIRMWARE, b"")
    parsed = Frame.parse(frame)
    assert parsed.cmd == Cmd.READ_FIRMWARE
    assert parsed.raw == frame
    assert len(parsed.payload) == FRAME_LEN - 3


def test_parse_wrong_length():
    with pytest.raises(ProtocolError):
        Frame.parse(b"\x0f\x55")


def test_parse_bad_header():
    data = bytearray(FRAME_LEN)
    data[0] = 0xAA
    data[-1] = checksum(data[:-1])
    with pytest.raises(ProtocolError):
        Frame.parse(bytes(data))


def test_parse_bad_checksum_strict():
    frame = bytearray(encode(Cmd.READ_BASIC))
    frame[-1] ^= 0xFF
    with pytest.raises(ProtocolError):
        Frame.parse(bytes(frame), strict=True)


def test_parse_bad_checksum_nonstrict_allowed():
    # Non-strict is used during probe/reverse-engineering so we still see
    # frames from e.g. MC3000's buggy firmware-version response.
    frame = bytearray(encode(Cmd.READ_FIRMWARE))
    frame[-1] ^= 0xFF
    parsed = Frame.parse(bytes(frame), strict=False)
    assert parsed.cmd == Cmd.READ_FIRMWARE
