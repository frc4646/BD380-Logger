# Battery Tracking — Design

Plan for turning BD380 discharge logs into a durable record of every battery's history, and for using that record at FRC competitions to pick the right battery for each match.

## Stated assumptions

- **FRC context.** Nominal 12 V SLA batteries (MK ES17‑12 / similar), 17–18 Ah.
- **One battery per match.** 3-min matches roughly every 45 min → a battery does one match then rests. You can't full-charge an SLA in 45 min, so the pool must be big enough to rotate through the day (typically 4–8 batteries per robot).
- **Rest matters.** SLA chemistry recovers a few % capacity after rest; the selector should prefer batteries that have rested longest, not just the highest voltage.
- **Discharge tests happen off-cycle.** A BD380 capacity test takes 30–60 min at realistic currents — it cannot run between matches. Schedule tests during practice day, evenings, or in the off-season.
- **Offline-first.** Venue Wi-Fi is unreliable; the system must work with zero connectivity and sync opportunistically.
- **Single source of truth is SQLite** on a pit laptop. Cloud is a mirror, not the primary.
- **Python stack.** Reuses the BD380 logger's runtime; shared DB layer means the logger writes directly to the same DB used by the pit app.
- **Battery identity via printed QR codes.** Cheap, no new hardware, readable by any phone. NFC is a v2 upgrade.

Redirect me on any of these if they're wrong.

## Core data model

Six tables, SQLite. IDs are ULIDs (sortable, offline-safe, no collisions across laptops).

```
battery
  id              TEXT PK            -- ULID; QR code encodes this
  label           TEXT               -- human name ("#7", "Blue")
  manufacturer    TEXT
  model           TEXT
  nominal_Ah      REAL
  purchased_on    DATE
  retired_on      DATE NULL          -- null = still in service
  notes           TEXT

event
  id              TEXT PK
  name            TEXT               -- "Week 3 Regional"
  starts_on       DATE
  ends_on         DATE
  location        TEXT

charge_session
  id              TEXT PK
  battery_id      FK battery
  charger_id      TEXT               -- free text; later a table
  started_at      TIMESTAMPTZ
  ended_at        TIMESTAMPTZ
  charged_mAh     INTEGER
  charged_mWh     INTEGER
  notes           TEXT

discharge_session                    -- produced by the BD380 logger
  id              TEXT PK
  battery_id      FK battery
  device_id       TEXT               -- BD380 serial/BLE address
  started_at      TIMESTAMPTZ
  ended_at        TIMESTAMPTZ
  cutoff_V        REAL
  current_A       REAL
  delivered_mAh   INTEGER
  delivered_mWh   INTEGER
  internal_mOhm   INTEGER            -- final reading
  log_path        TEXT               -- points at the JSONL session file
  notes           TEXT

match_usage
  id              TEXT PK
  battery_id      FK battery
  event_id        FK event
  match_key       TEXT               -- "qm42", "sf1m2", "f1m1"
  loaded_at       TIMESTAMPTZ
  returned_at     TIMESTAMPTZ NULL
  pre_V           REAL NULL          -- optional voltmeter reading
  post_V          REAL NULL
  notes           TEXT
```

Derived views (materialized nightly or on-demand):

```
battery_health      -- latest delivered_mAh, resistance trend, cycle count,
                    -- days since last discharge test, pass/fail flag
battery_schedule    -- for the current event: which batteries are "ready",
                    -- "charging", "in match", "resting"
```

## Where BD380 logs fit

The logger already writes JSONL + CSV per session (`recorder.py`). Extend it:

1. **Before a discharge starts**, CLI asks for (or accepts via flag) the battery ID — e.g. scan a QR with an external scanner/phone, paste the ULID.
2. On session start, insert a `discharge_session` row with `started_at` and the JSONL path.
3. On session end, update the row with `ended_at`, `delivered_mAh`, `delivered_mWh`, and the final `internal_mOhm` (derived from the last decoded sample).
4. The JSONL file itself stays on disk as the raw record; the DB has the summary row.

This means the BD380 logger and the pit-tracking app are two views of the same SQLite file. No import step, no format conversion.

## Competition day workflow

The pit app (future) runs on the same laptop as the logger. Primary surfaces:

1. **Check-in screen.** Scan a battery → see its card: label, cycle count, last delivered mAh, resistance trend, flagged status (e.g., "capacity dropped 12 % in last 5 cycles"), and timeline of recent uses.
2. **Charger assignment.** Scan battery + charger → starts a `charge_session`. When the charger signals done (manual or automated), capture charged mAh/mWh.
3. **Match loadout.** For each upcoming match, app suggests the top-N batteries (best recent capacity, not used in the last M matches, fully charged, resistance in band). Pit crew scans the battery actually loaded → `match_usage` with `loaded_at`.
4. **Post-match.** Scan battery on return → `returned_at`, optional post-match voltage, notes.
5. **Health overview.** Dashboard across all batteries: ready / resting / low / retired counts; flagged cards front-and-center.

## Sync strategy

Two tiers, opt-in:

- **Always-on local backup.** Every 60 s, copy SQLite to a timestamped file on a second disk / USB stick. Cheap insurance against laptop death at a venue.
- **Opportunistic cloud sync.** When Wi-Fi is available:
  - **Option A (simplest):** [Litestream](https://litestream.io) streams SQLite WAL frames to S3 / Backblaze. Restore is `litestream restore`. One-way (laptop → cloud); multi-laptop is not supported.
  - **Option B (if multiple laptops need to write):** Host Postgres via Supabase, treat SQLite as an offline cache, sync with a conflict-resolution layer (e.g. [PowerSync](https://www.powersync.com/) or [ElectricSQL](https://electric-sql.com/)). More moving parts — only worth it if the pit actually has ≥ 2 laptops editing the same data during a match.

Recommend **A** for v1. Graduate to B only if it becomes a pain.

## Battery identity (QR codes)

- Print sheets of Avery labels; each label encodes the battery's ULID as a QR.
- A ULID is URL-safe, so the QR can be `https://bd380.local/b/<ULID>` for direct linkage from any phone on the pit network once the pit app is up.
- Stick one on the top of the battery and one on the handle — SLA batteries get rotated, labels get scuffed, redundancy matters.
- Barcode scanners from Amazon (~$30) act as USB HID keyboards — they "type" the scanned string, so any text box becomes a scan target. No app changes needed.

## Stages

Rough sequencing so we don't try to build everything at once:

1. **DB schema + logger integration.** Add `battery` and `discharge_session` tables. Logger accepts `--battery <id>` and writes the summary row. No UI yet; queries via `sqlite3` CLI are fine.
2. **Label printing.** Tiny script that issues new ULIDs, renders a sheet of QR labels as PDF, and inserts the `battery` rows.
3. **Read-only health view.** CLI command `bd380 battery show <id>` prints history. `bd380 battery list` shows all with last-discharge capacity and cycle count.
4. **Charge tracking.** Add `charge_session` + a minimal CLI to open/close them. Scanners are USB HID so a terminal-loop works: `bd380 charge-start` → scan battery → scan charger → enter.
5. **Pit GUI.** PySide6 (shared with the BD380 live-plot GUI on the original plan) or a local web app (FastAPI + htmx runs offline on `localhost`). Match loadout, suggestions, post-match capture.
6. **Sync.** Litestream to S3.

Stages 1–4 are the minimum viable competition setup: batteries have identity, every discharge is recorded with owner, every match records which battery was used. Everything above that is quality-of-life.

## Open questions

- **Charger integration.** We're logging BD380 *discharge*. Charge logging means either reading from the charger's own protocol (e.g. a SkyRC charger) — same RE approach as BD380 — or just manually entering "charged, full" at the end. Which?
- **Match key source.** Pull match schedule from TBA / FRC Events API, or type them in? Auto is nicer but adds internet dependency.
- **Resistance-based flagging thresholds.** Need a few hundred discharge sessions across healthy and tired batteries before we can set these empirically. For now, flag by trend (X % drop vs rolling median) rather than absolute numbers.
- **Multi-robot teams.** Do we track which robot (practice/comp) each match used, or is that over-engineered?

## What I'd do next

If this shape looks right, stage 1 is small: add `bd380/db.py` (SQLite + schema migrations via plain `CREATE TABLE IF NOT EXISTS`), a `--battery` flag on `bd380 log`, and a summary write-back when the session ends. That's a concrete follow-up to the BD380 logger without committing to the whole pit app yet.
