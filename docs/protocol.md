# BD380 BLE Protocol — Notes

Living document. Update as bytes are decoded. Timestamp entries so we can trace where a given piece of knowledge came from.

## Status

- [ ] GATT service/characteristic UUIDs confirmed
- [ ] Advertising name / identification pattern known
- [ ] Frame header/length confirmed
- [ ] Channel-data frame fields mapped
- [ ] Command codes enumerated
- [ ] Checksum formula confirmed

## Working hypothesis (unverified — inherited from MC3000)

| Item | Guess | Source |
|---|---|---|
| Service UUID | `0000ffe0-0000-1000-8000-00805f9b34fb` | SkyRC family pattern |
| Char UUID (notify+write) | `0000ffe1-0000-1000-8000-00805f9b34fb` | SkyRC family pattern |
| Frame length | 20 bytes | MC3000 |
| Header byte | `0x0F` | MC3000 |
| Checksum | `sum(bytes[0:19]) & 0xFF` at byte 19 | MC3000 |
| Read channel data cmd | `0x55` | MC3000 (may not apply) |
| Read firmware cmd | `0x57` | MC3000 (known buggy checksum) |

## Observations

_(fill in after `scripts/probe.py` runs)_

### Advertising

- Address:
- Name:
- Advertised service UUIDs:
- Manufacturer data:

### GATT table

```
# paste `service …` / `  char …` lines from scripts/probe.py output
```

### Notifications captured

```
# first ~30 lines of hex from scripts/probe.py with device idle
```

```
# first ~30 lines with a discharge running at known setpoints
# (record the BD380 on-screen values at the moment each line was captured)
```

### Field mapping (once decoded)

| Byte offset | Width | Endian | Scale | Field | Notes |
|---|---|---|---|---|---|
| | | | | voltage_mV | |
| | | | | current_mA | |
| | | | | capacity_mAh | |
| | | | | energy_mWh | |
| | | | | temp_C | |
| | | | | internal_mOhm | |
| | | | | channel | |

## Sniffing the iPhone (fallback)

1. Install the Bluetooth debug profile on the iPhone running SkyCharger: <https://developer.apple.com/bug-reporting/profiles-and-logs/> (Bluetooth).
2. Reboot the phone. Connect to the Mac.
3. Run Apple's **PacketLogger** (Additional Tools for Xcode).
4. Start capture → pair BD380 in SkyCharger → run a discharge → stop capture.
5. Save `.pklg`; open in PacketLogger or Wireshark.
6. Filter to the BD380's connection handle. Extract GATT writes (host → device) and notifications (device → host). Annotate into the table above.

## References

- `kroimon/skyrc-ble` — <https://github.com/kroimon/skyrc-ble>
- `kolinger/skyrc-mc3000` — <https://github.com/kolinger/skyrc-mc3000> (see `mc3000ble.py` for command table)
