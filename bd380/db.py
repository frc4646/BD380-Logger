"""SQLite database layer for battery tracking."""

from __future__ import annotations

import os
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from ulid import ULID

from .models import Battery, BeakReading, DischargeSession

# Schema DDL
_SCHEMA = """
CREATE TABLE IF NOT EXISTS battery (
    id              TEXT PRIMARY KEY,
    label           TEXT NOT NULL,
    manufacturer    TEXT,
    model           TEXT,
    nominal_Ah      REAL,
    year            INTEGER,
    purchased_on    TEXT,
    retired_on      TEXT,
    notes           TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_battery_label ON battery(label COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS discharge_session (
    id              TEXT PRIMARY KEY,
    battery_id      TEXT,
    device_address  TEXT,
    started_at      TEXT NOT NULL,
    ended_at        TEXT,
    status          TEXT NOT NULL DEFAULT 'active',
    cutoff_V        REAL,
    current_A       REAL,
    delivered_mAh   INTEGER,
    delivered_mWh   INTEGER,
    final_mOhm      INTEGER,
    final_voltage_mV INTEGER,
    duration_s      INTEGER,
    sample_count    INTEGER,
    log_path        TEXT,
    notes           TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    FOREIGN KEY (battery_id) REFERENCES battery(id)
);

CREATE INDEX IF NOT EXISTS idx_discharge_session_battery_id ON discharge_session(battery_id);
CREATE INDEX IF NOT EXISTS idx_discharge_session_started_at ON discharge_session(started_at);

CREATE TABLE IF NOT EXISTS discharge_data (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL,
    elapsed_s       REAL NOT NULL,
    voltage_mV      INTEGER NOT NULL,
    current_mA      INTEGER NOT NULL,
    capacity_mAh    INTEGER NOT NULL,
    energy_mWh      INTEGER NOT NULL,
    temp_C          INTEGER,
    resistance_mOhm INTEGER,
    FOREIGN KEY (session_id) REFERENCES discharge_session(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_discharge_data_session_id ON discharge_data(session_id);
"""


def get_default_db_path() -> Path:
    """Return platform-appropriate default database path.

    - macOS: ~/Library/Application Support/bd380/bd380.db
    - Windows: %APPDATA%/bd380/bd380.db
    - Linux: ~/.local/share/bd380/bd380.db
    """
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "bd380" / "bd380.db"


def utcnow_iso() -> str:
    """Return current UTC time as ISO8601 string with Z suffix."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _add_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    if column not in _table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def _migration_1_baseline(conn: sqlite3.Connection) -> None:
    """Original schema. Databases created before versioning may lack ``battery.year``."""
    conn.executescript(_SCHEMA)
    _add_column(conn, "battery", "year", "INTEGER")


def _migration_2_session_metadata(conn: sqlite3.Connection) -> None:
    """End reason + timeout on sessions; wall time, state, probe temp on samples."""
    _add_column(conn, "discharge_session", "timeout_s", "INTEGER")
    _add_column(conn, "discharge_session", "end_reason", "TEXT")
    _add_column(conn, "discharge_data", "wall_time", "TEXT")
    _add_column(conn, "discharge_data", "state", "INTEGER")
    _add_column(conn, "discharge_data", "temp_ext_C", "INTEGER")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_discharge_session_status ON discharge_session(status)"
    )


def _migration_3_beak_readings(conn: sqlite3.Connection) -> None:
    """Optional Battery Beak readings."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS beak_reading (
            id               TEXT PRIMARY KEY,
            battery_id       TEXT NOT NULL,
            taken_at         TEXT NOT NULL,
            voltage_V        REAL,
            resistance_mOhm  REAL,
            soc_pct          REAL,
            status           TEXT,
            notes            TEXT,
            created_at       TEXT NOT NULL,
            FOREIGN KEY (battery_id) REFERENCES battery(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_beak_reading_battery
            ON beak_reading(battery_id, taken_at);
        """
    )


# Ordered list of migrations. A database at user_version N has had the first N applied.
# Append only — never edit or reorder an entry once it has shipped.
MIGRATIONS = [
    _migration_1_baseline,
    _migration_2_session_metadata,
    _migration_3_beak_readings,
]
SCHEMA_VERSION = len(MIGRATIONS)


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def init_schema(conn: sqlite3.Connection) -> None:
    """Bring the database up to the current schema version (idempotent)."""
    version = schema_version(conn)
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema v{version} is newer than this app supports (v{SCHEMA_VERSION}). "
            "Upgrade bd380."
        )
    for number, migration in enumerate(MIGRATIONS[version:], start=version + 1):
        migration(conn)
        conn.execute(f"PRAGMA user_version = {number}")
        conn.commit()


def open_db(path: Path | str | None = None) -> sqlite3.Connection:
    """Open a long-lived connection (caller closes it).

    Creates parent directories and migrates the schema. Uses WAL mode so the
    GUI and CLI can share the database.
    """
    db_path = Path(path) if path else get_default_db_path()
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    init_schema(conn)
    return conn


@contextmanager
def connect(path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager around ``open_db`` for short-lived use."""
    conn = open_db(path)
    try:
        yield conn
    finally:
        conn.close()


# --- Battery operations ---


def create_battery(
    conn: sqlite3.Connection,
    *,
    label: str,
    manufacturer: str | None = None,
    model: str | None = None,
    nominal_Ah: float | None = None,
    year: int | None = None,
    purchased_on: str | None = None,
    notes: str | None = None,
) -> str:
    """Insert a new battery, return its ULID."""
    battery_id = str(ULID())
    now = utcnow_iso()
    conn.execute(
        """
        INSERT INTO battery (id, label, manufacturer, model, nominal_Ah, year, purchased_on, notes, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (battery_id, label, manufacturer, model, nominal_Ah, year, purchased_on, notes, now, now),
    )
    return battery_id


def get_battery_by_id(conn: sqlite3.Connection, battery_id: str) -> Battery | None:
    """Fetch a battery by its ULID."""
    row = conn.execute("SELECT * FROM battery WHERE id = ?", (battery_id,)).fetchone()
    return Battery.from_row(row) if row else None


def get_battery_by_label(
    conn: sqlite3.Connection,
    label: str,
    *,
    case_sensitive: bool = False,
) -> Battery | None:
    """Fetch a battery by its label.

    Args:
        conn: Database connection.
        label: Label to search for.
        case_sensitive: If False (default), uses case-insensitive matching.

    Returns:
        Battery if found, None otherwise.
    """
    if case_sensitive:
        row = conn.execute("SELECT * FROM battery WHERE label = ?", (label,)).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM battery WHERE label = ? COLLATE NOCASE", (label,)
        ).fetchone()
    return Battery.from_row(row) if row else None


def resolve_battery(conn: sqlite3.Connection, id_or_label: str) -> Battery | None:
    """Resolve a battery by ID (if ULID-like) or label.

    Resolution order:
    1. Exact ID match (if input looks like a ULID - 26 alphanumeric chars)
    2. Exact label match (case-insensitive)
    3. None if not found

    Does NOT support partial/fuzzy matching to avoid ambiguity.
    """
    # Check if it looks like a ULID (26 alphanumeric chars)
    if len(id_or_label) == 26 and id_or_label.isalnum():
        battery = get_battery_by_id(conn, id_or_label)
        if battery:
            return battery
    # Try label match
    return get_battery_by_label(conn, id_or_label)


_BATTERY_ORDER_COLUMNS = {"label", "created_at", "updated_at", "manufacturer", "model", "year"}


def list_batteries(
    conn: sqlite3.Connection,
    *,
    include_retired: bool = False,
    order_by: str = "label",
) -> list[Battery]:
    """List all batteries, optionally including retired ones."""
    if order_by not in _BATTERY_ORDER_COLUMNS:
        raise ValueError(f"Cannot order batteries by {order_by!r}")
    if include_retired:
        query = f"SELECT * FROM battery ORDER BY {order_by} COLLATE NOCASE"
    else:
        query = f"SELECT * FROM battery WHERE retired_on IS NULL ORDER BY {order_by} COLLATE NOCASE"
    rows = conn.execute(query).fetchall()
    return [Battery.from_row(row) for row in rows]


def update_battery(
    conn: sqlite3.Connection,
    battery_id: str,
    **updates: str | float | None,
) -> bool:
    """Update battery fields. Returns True if row was updated."""
    if not updates:
        return False
    updates["updated_at"] = utcnow_iso()
    set_clause = ", ".join(f"{k} = ?" for k in updates.keys())
    values = list(updates.values()) + [battery_id]
    cursor = conn.execute(
        f"UPDATE battery SET {set_clause} WHERE id = ?",
        values,
    )
    return cursor.rowcount > 0


def retire_battery(conn: sqlite3.Connection, battery_id: str) -> bool:
    """Mark a battery as retired (sets retired_on to now)."""
    now = utcnow_iso()
    cursor = conn.execute(
        "UPDATE battery SET retired_on = ?, updated_at = ? WHERE id = ?",
        (now, now, battery_id),
    )
    return cursor.rowcount > 0


# --- Discharge session operations ---


def create_discharge_session(
    conn: sqlite3.Connection,
    *,
    battery_id: str | None = None,
    device_address: str | None = None,
    cutoff_V: float | None = None,
    current_A: float | None = None,
    timeout_s: int | None = None,
    log_path: str | None = None,
    started_at: str | None = None,
) -> str:
    """Insert a new discharge session, return its ULID."""
    session_id = str(ULID())
    now = utcnow_iso()
    conn.execute(
        """
        INSERT INTO discharge_session
            (id, battery_id, device_address, started_at, status, cutoff_V, current_A, timeout_s,
             log_path, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)
        """,
        (session_id, battery_id, device_address, started_at or now, cutoff_V, current_A,
         timeout_s, log_path, now, now),
    )
    return session_id


def get_discharge_session(conn: sqlite3.Connection, session_id: str) -> DischargeSession | None:
    """Fetch a discharge session by ID."""
    row = conn.execute("SELECT * FROM discharge_session WHERE id = ?", (session_id,)).fetchone()
    return DischargeSession.from_row(row) if row else None


def complete_discharge_session(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    delivered_mAh: int | None = None,
    delivered_mWh: int | None = None,
    final_mOhm: int | None = None,
    final_voltage_mV: int | None = None,
    duration_s: int | None = None,
    sample_count: int | None = None,
    status: str = "completed",
    end_reason: str | None = None,
    ended_at: str | None = None,
) -> bool:
    """Mark a session as finished with final values."""
    now = utcnow_iso()
    cursor = conn.execute(
        """
        UPDATE discharge_session
        SET ended_at = ?, status = ?, end_reason = ?, delivered_mAh = ?, delivered_mWh = ?,
            final_mOhm = ?, final_voltage_mV = ?, duration_s = ?, sample_count = ?, updated_at = ?
        WHERE id = ?
        """,
        (ended_at or now, status, end_reason, delivered_mAh, delivered_mWh, final_mOhm,
         final_voltage_mV, duration_s, sample_count, now, session_id),
    )
    return cursor.rowcount > 0


def list_sessions_for_battery(
    conn: sqlite3.Connection,
    battery_id: str,
    *,
    limit: int | None = None,
) -> list[DischargeSession]:
    """List discharge sessions for a battery, newest first."""
    query = "SELECT * FROM discharge_session WHERE battery_id = ? ORDER BY started_at DESC"
    params: tuple = (battery_id,)
    if limit:
        query += " LIMIT ?"
        params += (int(limit),)
    rows = conn.execute(query, params).fetchall()
    return [DischargeSession.from_row(row) for row in rows]


def get_latest_session_for_battery(
    conn: sqlite3.Connection,
    battery_id: str,
) -> DischargeSession | None:
    """Get the most recent discharge session for a battery."""
    row = conn.execute(
        "SELECT * FROM discharge_session WHERE battery_id = ? ORDER BY started_at DESC LIMIT 1",
        (battery_id,),
    ).fetchone()
    return DischargeSession.from_row(row) if row else None


def list_all_sessions(
    conn: sqlite3.Connection,
    *,
    limit: int | None = None,
    include_unassociated: bool = True,
) -> list[DischargeSession]:
    """List all discharge sessions, newest first."""
    if include_unassociated:
        query = "SELECT * FROM discharge_session ORDER BY started_at DESC"
    else:
        query = "SELECT * FROM discharge_session WHERE battery_id IS NOT NULL ORDER BY started_at DESC"
    params: tuple = ()
    if limit:
        query += " LIMIT ?"
        params = (int(limit),)
    rows = conn.execute(query, params).fetchall()
    return [DischargeSession.from_row(row) for row in rows]


def delete_discharge_session(conn: sqlite3.Connection, session_id: str) -> bool:
    """Delete a discharge session and its data. Returns True if deleted."""
    # Delete data first (CASCADE should handle this, but be explicit)
    conn.execute("DELETE FROM discharge_data WHERE session_id = ?", (session_id,))
    cursor = conn.execute("DELETE FROM discharge_session WHERE id = ?", (session_id,))
    return cursor.rowcount > 0


def update_session_battery(
    conn: sqlite3.Connection,
    session_id: str,
    battery_id: str | None,
) -> bool:
    """Update a session's battery assignment. Returns True if updated."""
    now = utcnow_iso()
    cursor = conn.execute(
        "UPDATE discharge_session SET battery_id = ?, updated_at = ? WHERE id = ?",
        (battery_id, now, session_id),
    )
    return cursor.rowcount > 0


# --- Discharge data operations ---

_DATA_COLUMNS = (
    "elapsed_s", "voltage_mV", "current_mA", "capacity_mAh", "energy_mWh",
    "temp_C", "resistance_mOhm", "wall_time", "state", "temp_ext_C",
)


def insert_discharge_data(
    conn: sqlite3.Connection,
    session_id: str,
    elapsed_s: float,
    voltage_mV: int,
    current_mA: int,
    capacity_mAh: int,
    energy_mWh: int,
    temp_C: int | None = None,
    resistance_mOhm: int | None = None,
    wall_time: str | None = None,
    state: int | None = None,
    temp_ext_C: int | None = None,
) -> None:
    """Insert a single discharge data point."""
    insert_discharge_data_batch(
        conn,
        session_id,
        [(elapsed_s, voltage_mV, current_mA, capacity_mAh, energy_mWh, temp_C,
          resistance_mOhm, wall_time, state, temp_ext_C)],
    )


def insert_discharge_data_batch(
    conn: sqlite3.Connection,
    session_id: str,
    data: list[tuple],
) -> None:
    """Insert multiple discharge data points efficiently.

    Each tuple: (elapsed_s, voltage_mV, current_mA, capacity_mAh, energy_mWh, temp_C,
    resistance_mOhm[, wall_time, state, temp_ext_C]). Trailing fields may be omitted.
    """
    n = len(_DATA_COLUMNS)
    rows = [(session_id, *row, *([None] * (n - len(row)))) for row in data]
    conn.executemany(
        f"""
        INSERT INTO discharge_data (session_id, {", ".join(_DATA_COLUMNS)})
        VALUES ({", ".join("?" * (n + 1))})
        """,
        rows,
    )


def get_discharge_data(
    conn: sqlite3.Connection,
    session_id: str,
) -> list[dict]:
    """Get all discharge data points for a session, ordered by time."""
    rows = conn.execute(
        f"""
        SELECT {", ".join(_DATA_COLUMNS)}
        FROM discharge_data
        WHERE session_id = ?
        ORDER BY elapsed_s, id
        """,
        (session_id,),
    ).fetchall()
    return [dict(zip(_DATA_COLUMNS, row)) for row in rows]


def get_last_discharge_data(conn: sqlite3.Connection, session_id: str) -> dict | None:
    """Get the most recent data point for a session."""
    row = conn.execute(
        f"""
        SELECT {", ".join(_DATA_COLUMNS)}
        FROM discharge_data
        WHERE session_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (session_id,),
    ).fetchone()
    return dict(zip(_DATA_COLUMNS, row)) if row else None


def get_discharge_data_count(conn: sqlite3.Connection, session_id: str) -> int:
    """Get the number of data points for a session."""
    row = conn.execute(
        "SELECT COUNT(*) FROM discharge_data WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    return row[0] if row else 0


# --- Recovery ---


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def finalize_from_data(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    status: str,
    end_reason: str,
) -> bool:
    """Close a session using its stored samples for the final values."""
    last = get_last_discharge_data(conn, session_id)
    count = get_discharge_data_count(conn, session_id)
    return complete_discharge_session(
        conn,
        session_id,
        delivered_mAh=last["capacity_mAh"] if last else None,
        delivered_mWh=last["energy_mWh"] if last else None,
        final_mOhm=last["resistance_mOhm"] if last else None,
        final_voltage_mV=last["voltage_mV"] if last else None,
        duration_s=int(last["elapsed_s"]) if last else None,
        sample_count=count,
        status=status,
        end_reason=end_reason,
        ended_at=(last or {}).get("wall_time"),
    )


def recover_orphaned_sessions(
    conn: sqlite3.Connection,
    *,
    stale_after_s: float = 120.0,
    now: datetime | None = None,
) -> list[str]:
    """Close sessions left 'active' by a crash or power loss.

    A session counts as orphaned when nothing has been written to it for
    ``stale_after_s`` seconds, so a recording that is still running in another
    process (e.g. the CLI) is left alone. Returns the IDs that were closed.
    """
    now = now or datetime.now(timezone.utc)
    recovered = []
    rows = conn.execute(
        "SELECT id, started_at FROM discharge_session WHERE status = 'active'"
    ).fetchall()
    for row in rows:
        last = get_last_discharge_data(conn, row["id"])
        last_seen = _parse_iso((last or {}).get("wall_time")) or _parse_iso(row["started_at"])
        if last_seen is not None and (now - last_seen).total_seconds() < stale_after_s:
            continue
        finalize_from_data(conn, row["id"], status="interrupted", end_reason="interrupted")
        recovered.append(row["id"])
    conn.commit()
    return recovered


def find_resumable_session(
    conn: sqlite3.Connection,
    device_address: str | None,
    elapsed_s: float,
    *,
    now: datetime | None = None,
    slack_s: float = 120.0,
) -> DischargeSession | None:
    """Find an unfinished session that the device is still running.

    Used when the device reports it is mid-discharge but we have no session
    open (app restart, reconnect after a long drop). A session matches if it
    is for the same device, did not complete normally, and its last sample is
    consistent with the device's timer having kept running since then.
    """
    if not device_address:
        return None
    now = now or datetime.now(timezone.utc)
    row = conn.execute(
        "SELECT * FROM discharge_session WHERE device_address = ? ORDER BY started_at DESC LIMIT 1",
        (device_address,),
    ).fetchone()
    if row is None or row["status"] not in ("active", "aborted", "interrupted"):
        return None
    last = get_last_discharge_data(conn, row["id"])
    last_wall = _parse_iso((last or {}).get("wall_time"))
    if last is None or last_wall is None:
        return None
    # The device timer keeps running while we're away, so for the same discharge
    # the elapsed time must have advanced by the same amount as the wall clock.
    gap_elapsed = elapsed_s - last["elapsed_s"]
    gap_wall = (now - last_wall).total_seconds()
    if gap_elapsed < 0 or abs(gap_elapsed - gap_wall) > slack_s:
        return None
    return DischargeSession.from_row(row)


def reopen_session(conn: sqlite3.Connection, session_id: str) -> None:
    """Mark a previously closed session active again (resume)."""
    conn.execute(
        """
        UPDATE discharge_session
        SET status = 'active', end_reason = NULL, ended_at = NULL, updated_at = ?
        WHERE id = ?
        """,
        (utcnow_iso(), session_id),
    )


def update_session_notes(conn: sqlite3.Connection, session_id: str, notes: str | None) -> bool:
    """Set a session's free-text notes."""
    cursor = conn.execute(
        "UPDATE discharge_session SET notes = ?, updated_at = ? WHERE id = ?",
        (notes or None, utcnow_iso(), session_id),
    )
    return cursor.rowcount > 0


# A run that went all the way to cutoff, so its capacity is meaningful.
# Sessions recorded before end reasons existed count if they completed.
_FULL_TEST_WHERE = "status = 'completed' AND (end_reason = 'cutoff' OR end_reason IS NULL)"


def get_previous_full_test(
    conn: sqlite3.Connection,
    battery_id: str,
    *,
    before: str | None = None,
    exclude_id: str | None = None,
) -> DischargeSession | None:
    """Most recent session for a battery that ran to cutoff.

    Sessions from before end reasons were recorded count if they completed.
    """
    query = f"SELECT * FROM discharge_session WHERE battery_id = ? AND {_FULL_TEST_WHERE}"
    params: list = [battery_id]
    if before:
        query += " AND started_at < ?"
        params.append(before)
    if exclude_id:
        query += " AND id != ?"
        params.append(exclude_id)
    query += " ORDER BY started_at DESC LIMIT 1"
    row = conn.execute(query, params).fetchone()
    return DischargeSession.from_row(row) if row else None


def list_full_tests(conn: sqlite3.Connection, battery_id: str) -> list[DischargeSession]:
    """All sessions for a battery that ran to cutoff, oldest first."""
    rows = conn.execute(
        f"""
        SELECT * FROM discharge_session
        WHERE battery_id = ? AND {_FULL_TEST_WHERE} AND delivered_mAh IS NOT NULL
        ORDER BY started_at
        """,
        (battery_id,),
    ).fetchall()
    return [DischargeSession.from_row(row) for row in rows]


def start_voltages(
    conn: sqlite3.Connection, session_ids: list[str], *, max_current_mA: int = 500
) -> dict[str, float]:
    """Session id → voltage (V) of its first sample, taken before the load came on.

    The BD380 usually logs one sample at 0 s with almost no current flowing: the
    battery's resting voltage. When that sample was missed the run is left out.
    """
    if not session_ids:
        return {}
    out: dict[str, float] = {}
    for start in range(0, len(session_ids), 500):
        chunk = session_ids[start:start + 500]
        rows = conn.execute(
            f"""
            SELECT d.session_id, d.voltage_mV, d.current_mA
            FROM discharge_data d
            JOIN (SELECT session_id, MIN(elapsed_s) AS t FROM discharge_data
                  WHERE session_id IN ({",".join("?" * len(chunk))}) GROUP BY session_id) f
              ON f.session_id = d.session_id AND f.t = d.elapsed_s
            """,
            chunk,
        ).fetchall()
        for r in rows:
            if r["current_mA"] < max_current_mA and r["session_id"] not in out:
                out[r["session_id"]] = r["voltage_mV"] / 1000
    return out


def list_unassigned_sessions(
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[DischargeSession]:
    """Sessions not linked to any battery, newest first."""
    query = "SELECT * FROM discharge_session WHERE battery_id IS NULL ORDER BY started_at DESC"
    params: tuple = ()
    if limit:
        query += " LIMIT ?"
        params = (int(limit),)
    return [DischargeSession.from_row(row) for row in conn.execute(query, params).fetchall()]


# --- Battery Beak readings ---


def to_utc_iso(value: datetime | str | None) -> str:
    """Normalise a time to the stored UTC ISO form; None means now.

    Naive datetimes are taken as local time (what someone types in).
    """
    if value is None:
        return utcnow_iso()
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        parsed = value
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()  # local
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def add_beak_reading(
    conn: sqlite3.Connection,
    battery_id: str,
    *,
    taken_at: datetime | str | None = None,
    voltage_V: float | None = None,
    resistance_mOhm: float | None = None,
    soc_pct: float | None = None,
    status: str | None = None,
    notes: str | None = None,
) -> str:
    """Record a Battery Beak check. Any reading may be left out."""
    reading_id = str(ULID())
    conn.execute(
        """
        INSERT INTO beak_reading (id, battery_id, taken_at, voltage_V, resistance_mOhm,
                                  soc_pct, status, notes, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (reading_id, battery_id, to_utc_iso(taken_at), voltage_V, resistance_mOhm,
         soc_pct, status, notes, utcnow_iso()),
    )
    return reading_id


def list_beak_readings(conn: sqlite3.Connection, battery_id: str) -> list[BeakReading]:
    """A battery's Beak readings, newest first."""
    rows = conn.execute(
        "SELECT * FROM beak_reading WHERE battery_id = ? ORDER BY taken_at DESC",
        (battery_id,),
    ).fetchall()
    return [BeakReading.from_row(r) for r in rows]


def latest_beak_readings(conn: sqlite3.Connection) -> dict[str, BeakReading]:
    """battery id → its most recent Beak reading."""
    rows = conn.execute(
        """
        SELECT * FROM beak_reading AS b
        WHERE taken_at = (SELECT MAX(taken_at) FROM beak_reading WHERE battery_id = b.battery_id)
        ORDER BY id
        """
    ).fetchall()
    return {r["battery_id"]: BeakReading.from_row(r) for r in rows}


def beak_statuses(conn: sqlite3.Connection) -> list[str]:
    """Status words entered so far (the Beak's verdict, e.g. "Good")."""
    rows = conn.execute(
        "SELECT DISTINCT status FROM beak_reading WHERE status IS NOT NULL ORDER BY status"
    ).fetchall()
    return [r["status"] for r in rows]


def delete_beak_reading(conn: sqlite3.Connection, reading_id: str) -> bool:
    return conn.execute("DELETE FROM beak_reading WHERE id = ?", (reading_id,)).rowcount > 0


def latest_run_activity(conn: sqlite3.Connection) -> dict[str, tuple[str | None, bool]]:
    """battery id → (end of its latest finished run, whether a run is recording now)."""
    rows = conn.execute(
        """
        SELECT battery_id,
               MAX(CASE WHEN status != 'active' THEN COALESCE(ended_at, started_at) END) AS ended,
               MAX(status = 'active') AS active
        FROM discharge_session WHERE battery_id IS NOT NULL GROUP BY battery_id
        """
    ).fetchall()
    return {r["battery_id"]: (r["ended"], bool(r["active"])) for r in rows}
