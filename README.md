# BD380 Logger

Data logger for the SkyRC BD380 battery discharger/analyzer. Talks to the device over BLE and records discharge sessions to JSONL + CSV for later analysis.

> Status: early reverse engineering. The BLE protocol is not documented by SkyRC — what's implemented here is built by probing the device and by analogy with related SkyRC chargers (`kroimon/skyrc-ble`, `kolinger/skyrc-mc3000`). Expect incomplete decoding until the protocol notes in `docs/protocol.md` fill in.

## Install

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# For the desktop GUI, also install the gui extras
pip install -e ".[gui]"
```

Requires Python 3.11+. Works on macOS and Windows via [Bleak](https://github.com/hbldh/bleak).

## Usage

```bash
# List nearby BLE devices that look like a BD380
bd380 scan

# Record a session (Ctrl-C to stop; writes session.jsonl + session.csv)
bd380 log --address <BLE-UUID> --out session.jsonl

# Launch the desktop GUI
bd380-gui
```

## GUI

The PySide6 GUI ([bd380/gui/](bd380/gui/)) wraps the same BLE transport in an interactive window with live plotting, a battery library, and a SQLite-backed session history.

![Main window](docs/main.png)

Layout:

- **Device panel** — scan for BD380s, connect/disconnect, toggle auto-reconnect on dropped links.
- **Control panel** — set discharge current, cutoff voltage, and timeout, then start/stop the discharger remotely.
- **Battery panel** — create/edit batteries in the library; the selected battery is attached to new sessions.
- **Status panel** — live voltage, current, capacity, energy, internal resistance, temperature, and elapsed time.
- **Plot widget** — live curves with optional overlays of past sessions for the selected battery.
- **History panel** — past discharge sessions for the selected battery; check up to four to overlay on the live plot.
- **Compare Sessions** — separate dialog ([comparison_dialog.py](bd380/gui/widgets/comparison_dialog.py)) for plotting any two fields (V, A, Ah, Wh, mΩ, °C, t) across many sessions at once.

![Compare sessions dialog](docs/compare.png)

Behavior notes:

- Sessions auto-start when the device reports it has entered discharge state and auto-end when it stops or the link drops; nothing extra to click after pressing **Start Discharge**.
- Samples are written to SQLite ([bd380/db.py](bd380/db.py)) in batches of 10 to keep the UI responsive.
- While connected, the GUI prevents system sleep ([bd380/power.py](bd380/power.py)) so long discharges aren't interrupted.
- Qt and asyncio share an event loop via [qasync](https://github.com/CabbageDevelopment/qasync); BLE work runs on the same loop through [BLEWorker](bd380/gui/workers/ble_worker.py).
- The last-connected device address is remembered between launches ([bd380/gui/config.py](bd380/gui/config.py)).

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
  transport.py     # BLE I/O via Bleak
  protocol.py      # frame encode/decode
  device.py        # high-level async API
  recorder.py      # JSONL + CSV session writer
  db.py            # SQLite store for sessions + samples
  power.py         # cross-platform sleep inhibitor
  cli.py           # bd380 CLI entrypoint
  gui/             # PySide6 desktop app (bd380-gui)
    app.py         # qasync entry point
    main_window.py # top-level window + signal wiring
    widgets/       # device, control, battery, status, history, plot, compare
    workers/       # BLEWorker bridging asyncio and Qt signals
    models/        # AppState, SampleBuffer, overlay data
scripts/probe.py   # raw notification dumper
docs/protocol.md   # living protocol notes
tests/             # pytest, fixture-based decode tests
```

## License

MIT — see [LICENSE](LICENSE). Same license as [kroimon/skyrc-ble](https://github.com/kroimon/skyrc-ble), which this project draws protocol cues from.
