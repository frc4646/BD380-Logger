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

from .models import Battery, DischargeSession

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


def init_schema(conn: sqlite3.Connection) -> None:
    """Create tables if they don't exist (idempotent)."""
    conn.executescript(_SCHEMA)
    _migrate_schema(conn)


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Apply any necessary schema migrations."""
    # Check if 'year' column exists in battery table
    cursor = conn.execute("PRAGMA table_info(battery)")
    columns = {row[1] for row in cursor.fetchall()}

    if "year" not in columns:
        conn.execute("ALTER TABLE battery ADD COLUMN year INTEGER")


@contextmanager
def connect(path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager for database connections.

    Creates parent directories and initializes schema if needed.
    Uses WAL mode for better concurrency.

    Args:
        path: Database path, or None for default location.

    Yields:
        sqlite3.Connection with row_factory=sqlite3.Row
    """
    db_path = Path(path) if path else get_default_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row

    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        init_schema(conn)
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


def list_batteries(
    conn: sqlite3.Connection,
    *,
    include_retired: bool = False,
    order_by: str = "label",
) -> list[Battery]:
    """List all batteries, optionally including retired ones."""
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
    log_path: str | None = None,
) -> str:
    """Insert a new discharge session, return its ULID."""
    session_id = str(ULID())
    now = utcnow_iso()
    conn.execute(
        """
        INSERT INTO discharge_session
            (id, battery_id, device_address, started_at, status, cutoff_V, current_A, log_path, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)
        """,
        (session_id, battery_id, device_address, now, cutoff_V, current_A, log_path, now, now),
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
) -> bool:
    """Mark a session as completed with final values."""
    now = utcnow_iso()
    cursor = conn.execute(
        """
        UPDATE discharge_session
        SET ended_at = ?, status = ?, delivered_mAh = ?, delivered_mWh = ?,
            final_mOhm = ?, final_voltage_mV = ?, duration_s = ?, sample_count = ?, updated_at = ?
        WHERE id = ?
        """,
        (now, status, delivered_mAh, delivered_mWh, final_mOhm, final_voltage_mV, duration_s, sample_count, now, session_id),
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
    if limit:
        query += f" LIMIT {limit}"
    rows = conn.execute(query, (battery_id,)).fetchall()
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
    if limit:
        query += f" LIMIT {limit}"
    rows = conn.execute(query).fetchall()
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
) -> None:
    """Insert a single discharge data point."""
    conn.execute(
        """
        INSERT INTO discharge_data
            (session_id, elapsed_s, voltage_mV, current_mA, capacity_mAh, energy_mWh, temp_C, resistance_mOhm)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (session_id, elapsed_s, voltage_mV, current_mA, capacity_mAh, energy_mWh, temp_C, resistance_mOhm),
    )


def insert_discharge_data_batch(
    conn: sqlite3.Connection,
    session_id: str,
    data: list[tuple[float, int, int, int, int, int | None, int | None]],
) -> None:
    """Insert multiple discharge data points efficiently.

    Each tuple: (elapsed_s, voltage_mV, current_mA, capacity_mAh, energy_mWh, temp_C, resistance_mOhm)
    """
    conn.executemany(
        """
        INSERT INTO discharge_data
            (session_id, elapsed_s, voltage_mV, current_mA, capacity_mAh, energy_mWh, temp_C, resistance_mOhm)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [(session_id, *row) for row in data],
    )


def get_discharge_data(
    conn: sqlite3.Connection,
    session_id: str,
) -> list[dict]:
    """Get all discharge data points for a session, ordered by time."""
    rows = conn.execute(
        """
        SELECT elapsed_s, voltage_mV, current_mA, capacity_mAh, energy_mWh, temp_C, resistance_mOhm
        FROM discharge_data
        WHERE session_id = ?
        ORDER BY elapsed_s
        """,
        (session_id,),
    ).fetchall()
    return [
        {
            "elapsed_s": row[0],
            "voltage_mV": row[1],
            "current_mA": row[2],
            "capacity_mAh": row[3],
            "energy_mWh": row[4],
            "temp_C": row[5],
            "resistance_mOhm": row[6],
        }
        for row in rows
    ]


def get_discharge_data_count(conn: sqlite3.Connection, session_id: str) -> int:
    """Get the number of data points for a session."""
    row = conn.execute(
        "SELECT COUNT(*) FROM discharge_data WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    return row[0] if row else 0
