# BD380 BLE Protocol — Notes

Living document. Update as bytes are decoded. Timestamp entries so we can trace where a given piece of knowledge came from.

## Status

- [x] GATT service/characteristic UUIDs confirmed (2026-04-15)
- [x] Advertising name / identification pattern known (2026-04-15)
- [x] Frame header/length confirmed (2026-04-15)
- [x] Status frame fields mapped and verified (2026-04-15)
- [x] Command codes enumerated (2026-04-15)
- [x] START_DISCHARGE command fully decoded (2026-04-15)
- [ ] Checksum formula confirmed (non-standard, varies by command)
- [ ] Other discharge modes (Constant Power) not yet captured

## Confirmed Protocol Details

| Item | Value | Source |
|---|---|---|
| Service UUID | `0000ffe0-0000-1000-8000-00805f9b34fb` | PacketLogger capture, confirmed |
| Char UUID (notify+write) | `0000ffe1-0000-1000-8000-00805f9b34fb` | PacketLogger capture, confirmed |
| Frame format | Variable length | PacketLogger capture |
| Header byte | `0x0F` | PacketLogger capture |
| Length field | `byte[1]` = total frame length - 2 | PacketLogger capture |
| Checksum | Non-standard, varies by cmd | See notes below |

### Frame Format

```
byte 0       : 0x0F (header)
byte 1       : frame length (total bytes - 2, i.e. excludes header and length byte)
byte 2       : command code
bytes 3..n-1 : payload
byte n       : checksum (algorithm varies)
```

### Command Codes

| Code | Name | Description |
|---|---|---|
| `0x71` | POLL_STATUS | Request current status (36-byte response) |
| `0x70` | START_DISCHARGE | Start a discharge session |
| `0xFE` | STOP | Stop current operation |
| `0x74` | SETTINGS | Device settings |
| `0x65` | UNKNOWN | Sent during init sequence |
| `0x57` | FIRMWARE | Firmware info query |

### Initialization Sequence

The SkyCharger app sends this sequence after connecting before polling:
1. `0f041357015e` — Firmware query (cmd 0x57)
2. `0f0365007e` — Unknown (cmd 0x65)
3. `0f0374008d` — Settings (cmd 0x74)

Then polling (cmd 0x71) works.

### Poll Command (0x71)

Request: `0f0471000071` (hardcoded, checksum is just cmd byte)

Response: 36 bytes total (34-byte length field, 32-byte payload)

## Advertising

- Address: `39EC546F-B9A4-54BD-174E-EDFCB431DBA9` (macOS UUID format)
- Name: `#Discharger-EA32` (last 4 chars may be device-specific)
- Advertised service UUIDs: `0000ffe0-...`

## Status Frame Field Mapping (cmd 0x71 response)

**Verified against BD380 display + app screenshots with ground truth values (2026-04-15).**

Payload offsets (0-indexed from byte 3 of full frame, i.e. payload start):

| Offset | Width | Endian | Units | Field | Notes |
|---|---|---|---|---|---|
| 0 | 1 | - | - | (unknown) | Always 0x00 |
| 1 | 1 | - | enum | state | 0x01=discharging, 0x02=idle |
| 2-3 | 2 | - | - | (unknown) | Always 0x0000 |
| 4 | 1 | - | 0.1A | setpoint_A | Current setpoint (single byte!) |
| 5 | 1 | - | - | (unknown) | Always 0x00 |
| 6-7 | 2 | BE | 0.1V | cutoff_V | Cutoff voltage |
| 8-9 | 2 | - | - | (unknown) | Always 0x0000 |
| 10-11 | 2 | BE | s | timeout | Configured timeout (e.g. 0x3840 = 14400s = 4h) |
| 12-13 | 2 | BE | 0.01V | voltage | Battery voltage → multiply by 10 for mV |
| 14-15 | 2 | BE | 10mA | current | Discharge current → multiply by 10 for mA |
| 16-17 | 2 | BE | - | (unknown) | Decreases over time, purpose unknown |
| 18-19 | 2 | - | - | (unknown) | Always 0x0000 |
| 20-21 | 2 | BE | s | timer_remaining | Countdown timer (seconds left) |
| 22 | 1 | - | °C | temp_ext | External temperature (probe) |
| 23 | 1 | - | °C | temp_int | Internal temperature (device) |
| 24-25 | 2 | BE | 0.1Wh | energy | Discharged energy → multiply by 100 for mWh |
| 26-27 | 2 | - | - | (unknown) | Always 0x0000 |
| 28-29 | 2 | BE | mAh | capacity | Discharged capacity |
| 30-31 | 2 | BE | mΩ | resistance | Internal resistance |

**Elapsed time calculation:** `elapsed_s = timeout - timer_remaining` (e.g. 14400 - 14370 = 30s)

### Example Frames

**Idle state** (setpoint 1.5A, cutoff 10.5V, battery at 12.39V, 21°C internal):
```
0f2271000200000f0000690000384004d70000000000000000141500010000000e002ba1
```

**Discharging** (2.0A setpoint, 1.99A actual, 16mAh discharged, 42mΩ IR):
```
0f2271000100001400006e0000384004c000c700f200003822161d000100000010002ab1
```

## START_DISCHARGE Command (0x70)

16-byte frame to start a discharge session.

| Offset | Width | Endian | Units | Field | Notes |
|---|---|---|---|---|---|
| 0 | 1 | - | - | header | Always 0x0F |
| 1 | 1 | - | - | length | Always 0x0E (14) |
| 2 | 1 | - | - | cmd | Always 0x70 |
| 3-4 | 2 | - | - | (reserved) | Always 0x0000 |
| 5-6 | 2 | BE | 0.1V | cutoff_V | Cutoff voltage |
| 7-8 | 2 | - | - | (reserved) | Always 0x0000 |
| 9-10 | 2 | BE | s | timeout | Discharge timeout in seconds |
| 11 | 1 | - | - | (reserved) | Always 0x00 (possibly mode byte?) |
| 12 | 1 | - | 0.1A | current | Discharge current |
| 13-14 | 2 | - | - | (reserved) | Always 0x0000 |
| 15 | 1 | - | - | checksum | `(sum(bytes[0:15]) - 0x1D) & 0xFF` |

### Example START_DISCHARGE Frames

**1.5A, 10.5V cutoff, 4h timeout:**
```
0f0e700000006900003840000f000060
```

**2.5A, 10.5V cutoff, 4h timeout:**
```
0f0e700000006900003840001900006a
```

**2.0A, 11.0V cutoff, 1h timeout (3600s = 0x0E10):**
```
0f0e7000000006e00000e100014000052
```

## STOP Command (0xFE)

5-byte frame to stop the current discharge.

```
0f03fe01ff
```

The checksum (0xFF) doesn't follow standard sum-mod-256. Hardcoded from capture.

## Checksum Notes

The BD380 uses non-standard checksums that vary by command:

| Command | Checksum Algorithm |
|---|---|
| 0x71 (POLL) | Just the command byte: `0x71` |
| 0x70 (START) | `(sum(bytes[0:n-1]) - 0x1D) & 0xFF` |
| 0xFE (STOP) | Unknown, hardcoded as `0xFF` |

We skip checksum validation on responses since the algorithm isn't fully understood.

## Unknown / Future Work

### Unexplored Discharge Modes

The BD380 likely supports Constant Power (CP) mode in addition to Constant Current (CC).
Reserved bytes in the START_DISCHARGE command may encode:
- **Byte [11]** — possibly mode selector (0x00 = CC, 0x01 = CP?)
- **Bytes [3-4]** — possibly power setpoint for CP mode

To reverse-engineer additional modes:
1. Use PacketLogger on iOS while starting a CP discharge in the SkyCharger app
2. Compare frame bytes to CC mode captures
3. Identify differing bytes as mode/parameter fields

### Unknown Status Fields

- **Bytes [16-17]** — Decreases over time during discharge. Possibly internal counter or debug value.

## References

- `kroimon/skyrc-ble` — <https://github.com/kroimon/skyrc-ble>
- `kolinger/skyrc-mc3000` — <https://github.com/kolinger/skyrc-mc3000> (see `mc3000ble.py` for command table)
- PacketLogger captures from SkyCharger iOS app (2026-04-15)
