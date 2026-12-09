# BD380 Logger

Data logger for the SkyRC BD380 battery discharger/analyzer. Talks to the device over BLE and records discharge sessions to a local SQLite database, with a desktop GUI for live plotting and comparing runs.

> Status: early reverse engineering. The BLE protocol is not documented by SkyRC — what's implemented here is built by probing the device and by analogy with related SkyRC chargers (`kroimon/skyrc-ble`, `kolinger/skyrc-mc3000`). Expect incomplete decoding until the protocol notes in `docs/protocol.md` fill in.

## Install

Quickest, with [uv](https://docs.astral.sh/uv/) — no venv to manage:

```bash
uv run bd380-gui          # from a checkout of this repo
```

Or with pip:

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

The GUI is included in the default install.

### macOS app

```bash
packaging/build_macos.sh
```

This builds `dist/BD380 Logger.app`; drag it to `/Applications`. It needs a working `.venv` (see above). The first time you scan, macOS asks for Bluetooth access *for BD380 Logger itself*, rather than for Terminal or VS Code as when running from the command line. Data is shared with the CLI: both use `~/Library/Application Support/bd380/bd380.db`.

The build is for the Mac it was built on (Apple Silicon or Intel) and is signed ad hoc, which is fine on your own machine. To give it to someone else they'll need to right-click → Open the first time, or it must be signed with a Developer ID and notarized. Requires Python 3.11+. Works on macOS and Windows via [Bleak](https://github.com/hbldh/bleak).

## Usage

```bash
# List nearby BLE devices that look like a BD380
bd380 scan

# Record sessions to the database (Ctrl-C to stop)
bd380 log --address <BLE-UUID> --battery "Blue"

# ...also dump every raw frame to JSONL (for protocol work)
bd380 log --address <BLE-UUID> --raw captures/run.jsonl

# Review what was recorded
bd380 session list --all
bd380 battery show "Blue"

# Battery health from full discharge tests (all batteries, or one in detail)
bd380 battery health
bd380 battery health "Blue"

# Launch the desktop GUI
bd380-gui
```

Runs are capped at 4 hours (the device's timeout).

### Without hardware

Both the CLI and the GUI can run against a simulated BD380 with a 12 V SLA battery. It speaks the real protocol, so everything above the BLE layer runs as-is:

```bash
bd380-gui --sim                       # 60x speed by default
bd380-gui --sim --sim-speed 600       # a full run in about 20 s
bd380-gui --sim --sim-drop-at 3000    # drop the link at 50 min to test reconnects
bd380 log --sim --current 5 --no-db   # CLI against the simulator, nothing saved
```

## GUI

The PySide6 GUI ([bd380/gui/](bd380/gui/)) wraps the same BLE transport in an interactive window with live plotting, a battery library, and a SQLite-backed session history.

![Main window](docs/main.png)

Layout:

- **Toolbar** — connection status, device picker, Scan and Connect/Disconnect. "Connect on Launch" and "Auto-Reconnect" are in the **Device** menu.
- **Battery** (sidebar) — the battery library with a health badge per battery (capacity vs the reference, and Match / Practice / Retire). The selected battery is attached to new runs; "Unassigned runs" collects runs recorded without one.
- **Run** (sidebar) — current (up to 25.5 A), chemistry preset or custom cutoff voltage, and timeout; **Standard Test** fills in the [standard test](#standard-test); Start/Stop. Starting without a battery asks first, and the run can be assigned afterwards.
- **Live Values** (sidebar) — voltage, current, capacity, energy, elapsed and estimated remaining time, temperature, internal resistance, and progress toward the expected capacity.
- **Plot** — live curves against time, Ah, or Wh, with up to four past runs overlaid, and the [reference curve](#standard-test) for the run's settings (the **Reference** checkbox). Hovering shows a cursor through every graph, a dot where it crosses each curve, and each curve's values there, including how far each run is above or below the reference. **Full Screen** (or **View → Full Screen Graphs**, ⌃⌘F) hides everything else; Esc returns.
- **History** — a sortable table of the selected battery's runs. Tick runs to overlay them, double-click for details and notes, right-click to assign to another battery or delete. Runs that didn't reach cutoff are greyed out.
- **Event Log** (dock, **View → Event Log**) — connections, runs starting and ending, and errors.
- **Battery Health** (**Battery Health** button in the toolbar, or ⇧⌘H) — every battery's latest capacity compared with the fleet, change since the last test, internal resistance and its rise since the first test, with capacity and resistance charted per full test (1, 2, 3…). Click a point or a test for its details.
- **Compare Sessions** (toolbar button, or ⇧⌘C) — plot any two fields (V, A, Ah, Wh, mΩ, °C, t) across many sessions at once, with a reference curve and a **Full Screen** button ([comparison_dialog.py](bd380/gui/widgets/comparison_dialog.py)).

Window size, panel sizes and the selected battery are remembered between launches; **View → Reset Layout** restores the defaults. ⌘W closes the frontmost window (on the main window it quits, asking first if a run is being recorded).

### Standard test

Every battery is tested the same way: **15 A to 11.0 V**. A healthy FRC battery takes about 45–50 minutes, and 15 A is closer to match load than slower rates, so differences in internal resistance show up. Results are only compared between runs at the same settings, so stick to it.

The **reference curve** is what a typical healthy battery in the fleet does on a test: voltage against Ah ([bd380/reference.py](bd380/reference.py)). It's drawn on the main plot and, with **Show reference**, in Compare Sessions, and it gives the first runs at new settings an ETA.

- **Measured** once at least 3 active batteries have a full run at those settings: the median of each battery's latest run, leaving out runs under 80% of the rest.
- **Calculated** until then, from the best-covered other settings. Under load a battery's voltage is roughly its resting voltage minus current × internal resistance, so the curve is shifted by the change in current × the batteries' median resistance (as the BD380 measures it, leads included) and cut at the new cutoff. It's cross-checked with Peukert's law, using exponents fitted to the MK ES17-12 datasheet, and marked *estimate uncertain* if the two disagree by more than 5%. From the fleet's 10 A runs both give about 11.5–11.8 Ah at 15 A.

### Battery health

![Battery health dialog](docs/health.png)

Health answers one question per battery: **match, practice, or retire?** ([bd380/health.py](bd380/health.py)). It uses only full tests (runs that reached cutoff), so stopped or timed-out runs don't skew it.

Each battery's latest full test is compared with the [reference curve](#standard-test) for that test's settings: what a typical healthy battery in the fleet delivers on the same test. Comparing like with like means tests from before the switch to the standard test still count, and each result is also shown as its equivalent on the standard test (**Std Ah**). Nominal capacity isn't used: it's quoted at the 20-hour rate, which no realistic test reaches.

| Rating | When |
| --- | --- |
| Match | capacity at least 85% of the reference, and voltage sag within 100 mV |
| Practice | 70–85% of the reference, or voltage sagging more than 100 mV below it under load |
| Retire | below 70% of the reference |
| Not rated | tested, but no reference for those settings yet |

**Sag** is how far the run's voltage sits below the reference through the middle of the discharge, compared at the same fraction of each one's own capacity and scaled to 15 A. What's left is mostly extra internal resistance, which is what browns a robot out in a match. On the April 2026 tests healthy batteries were between −131 and +2 mV; the two weakest were +128 and +141 mV.

⚠ marks warnings that don't change the rating but are worth a look: internal resistance up 50% since the first test, or capacity down 10% since the previous test at the same settings (often a charging or temperature problem, so retest).

The reference is the fleet's own median, so as the whole fleet ages the bar comes down with it. The Battery Health window shows what a typical battery delivers on the standard test; watch that number from season to season. Thresholds are constants at the top of `health.py`.

![Compare sessions dialog](docs/compare.png)

Behavior notes:

- Sessions auto-start when the device enters discharge and auto-end when it stops; nothing extra to click after pressing **Start**. A finished run opens a summary with the result, the change since the previous full test, and a notes box. Each session records why it ended: cutoff reached, timed out, stopped by user, stopped on device, disconnected, or app closed.
- A dropped BLE link doesn't end a session — the device keeps discharging, and recording continues after reconnecting. If the app is closed or crashes mid-run and is reopened while the device is still discharging, the same session is resumed. Sessions left open by a crash are closed automatically from their saved data on next launch.
- Session logic lives in [bd380/session.py](bd380/session.py) and is shared by the CLI and GUI. Every sample is saved to SQLite ([bd380/db.py](bd380/db.py)), committed every 2 s.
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
  session.py       # SessionRecorder: sample stream -> recorded sessions
  health.py        # battery health from full discharge tests
  reference.py     # standard test and reference (ideal) discharge curve
  recorder.py      # RawLog: optional raw JSONL dump (--raw)
  db.py            # SQLite store for sessions + samples, versioned migrations
  sim.py           # simulated BD380 (--sim)
  power.py         # cross-platform sleep inhibitor
  cli.py           # bd380 CLI entrypoint
  gui/             # PySide6 desktop app (bd380-gui)
    app.py         # qasync entry point
    main_window.py # top-level window + signal wiring
    widgets/       # device bar, battery, run control, live values, history, plot,
                   # event log, summary, health and compare dialogs
    workers/       # BLEWorker bridging asyncio and Qt signals
    models/        # AppState, SampleBuffer, overlay data
scripts/probe.py   # raw notification dumper
docs/protocol.md   # living protocol notes
tests/             # pytest, fixture-based decode tests
```

## License

MIT — see [LICENSE](LICENSE). Same license as [kroimon/skyrc-ble](https://github.com/kroimon/skyrc-ble), which this project draws protocol cues from.
