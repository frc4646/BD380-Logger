# BD380 BLE Protocol — Notes

Living document. Update as bytes are decoded. Timestamp entries so we can trace where a given piece of knowledge came from.

## Status

- [x] GATT service/characteristic UUIDs confirmed (2026-04-15)
- [x] Advertising name / identification pattern known (2026-04-15)
- [x] Frame header/length confirmed (2026-04-15)
- [x] Status frame fields mapped (2026-04-15)
- [x] Command codes enumerated (2026-04-15)
- [ ] Checksum formula confirmed (non-standard, varies by command)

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

Payload offsets (0-indexed from byte 3 of full frame):

| Offset | Width | Endian | Scale | Field | Notes |
|---|---|---|---|---|---|
| 1 | 1 | - | - | state | 0x01=discharging, 0x02=idle |
| 3-4 | 2 | BE | ÷10 | setpoint_A | Current setpoint in 0.1A units |
| 6-7 | 2 | BE | ÷10 | cutoff_V | Cutoff voltage in 0.1V units |
| 12-13 | 2 | BE | ×10 | voltage_mV | Battery voltage in 0.01V units |
| 14-15 | 2 | BE | - | current_mA | Discharge current in mA |
| 16-17 | 2 | BE | - | capacity_mAh | Discharged capacity in mAh |
| 20-21 | 2 | BE | - | resistance_mOhm | Internal resistance (maybe 0.1mΩ?) |
| 22 | 1 | - | - | temp_C | Temperature in °C |
| 28-29 | 2 | BE | - | elapsed_s | Elapsed time in seconds |
| 30-31 | 2 | BE | - | energy_mWh | Discharged energy in mWh |

### Example Frames

**Idle state** (setpoint 1.5A, cutoff 10.5V, battery at 12.39V, 20°C):
```
0f2271000200000f0000690000384004d70000000000000000141500010000000e002ba1
```

**Discharging** (1.5A setpoint, 149mA actual, 184mAh discharged):
```
0f2271000100000f0000690000384004d0009500b80000383b1315000000000002002b4b
```

## Checksum Notes

The BD380 uses a non-standard checksum that varies by command:
- For the poll command `0x71`, the checksum byte is simply `0x71` (the command byte itself)
- For other commands, it may be `sum(bytes) & 0xFF` or something else

We hardcode the exact poll command bytes from the capture and skip checksum validation on responses.

## References

- `kroimon/skyrc-ble` — <https://github.com/kroimon/skyrc-ble>
- `kolinger/skyrc-mc3000` — <https://github.com/kolinger/skyrc-mc3000> (see `mc3000ble.py` for command table)
- PacketLogger captures from SkyCharger iOS app (2026-04-15)
