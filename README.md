# BD380 Logger

Data logger for the SkyRC BD380 battery discharger/analyzer. Talks to the device over BLE and records discharge sessions to JSONL + CSV for later analysis.

> Status: early reverse engineering. The BLE protocol is not documented by SkyRC — what's implemented here is built by probing the device and by analogy with related SkyRC chargers (`kroimon/skyrc-ble`, `kolinger/skyrc-mc3000`). Expect incomplete decoding until the protocol notes in `docs/protocol.md` fill in.

## Install

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Requires Python 3.11+. Works on macOS and Windows via [Bleak](https://github.com/hbldh/bleak).

## Usage

```bash
# List nearby BLE devices that look like a BD380
bd380 scan

# Record a session (Ctrl-C to stop; writes session.jsonl + session.csv)
bd380 log --address <BLE-UUID> --out session.jsonl
```

## Reverse engineering workflow

When the blind BLE probe doesn't yield obvious frames:

```bash
# Phase A: dump everything the device notifies
python scripts/probe.py --address <BLE-UUID> --out captures/probe.log
```

If that stalls, capture traffic from the iPhone running SkyCharger using Apple's **PacketLogger** (part of Additional Tools for Xcode — requires the Bluetooth debug profile on the iPhone). Save the `.pklg` and annotate findings in `docs/protocol.md`.

## Layout

```
bd380/
  transport.py   # BLE I/O via Bleak
  protocol.py    # frame encode/decode
  device.py      # high-level async API
  recorder.py    # JSONL + CSV session writer
  cli.py         # bd380 CLI entrypoint
scripts/probe.py # raw notification dumper
docs/protocol.md # living protocol notes
tests/           # pytest, fixture-based decode tests
```
