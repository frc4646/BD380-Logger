"""Schema versioning tests."""

from __future__ import annotations

import sqlite3

import pytest

from bd380 import db

# Schema as shipped before versioning existed (user_version 0, no battery.year).
LEGACY_SCHEMA = """
CREATE TABLE battery (
    id TEXT PRIMARY KEY, label TEXT NOT NULL, manufacturer TEXT, model TEXT,
    nominal_Ah REAL, purchased_on TEXT, retired_on TEXT, notes TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE discharge_session (
    id TEXT PRIMARY KEY, battery_id TEXT, device_address TEXT, started_at TEXT NOT NULL,
    ended_at TEXT, status TEXT NOT NULL DEFAULT 'active', cutoff_V REAL, current_A REAL,
    delivered_mAh INTEGER, delivered_mWh INTEGER, final_mOhm INTEGER, final_voltage_mV INTEGER,
    duration_s INTEGER, sample_count INTEGER, log_path TEXT, notes TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE discharge_data (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, elapsed_s REAL NOT NULL,
    voltage_mV INTEGER NOT NULL, current_mA INTEGER NOT NULL, capacity_mAh INTEGER NOT NULL,
    energy_mWh INTEGER NOT NULL, temp_C INTEGER, resistance_mOhm INTEGER
);
INSERT INTO battery VALUES ('B1', 'Blue', NULL, NULL, 18.0, NULL, NULL, NULL, 't', 't');
INSERT INTO discharge_session (id, battery_id, started_at, status, delivered_mAh, created_at, updated_at)
    VALUES ('S1', 'B1', '2026-01-01T00:00:00Z', 'completed', 16000, 't', 't');
INSERT INTO discharge_data (session_id, elapsed_s, voltage_mV, current_mA, capacity_mAh, energy_mWh)
    VALUES ('S1', 0, 12700, 2000, 0, 0), ('S1', 1, 12690, 2000, 1, 12);
"""


@pytest.fixture
def legacy_path(tmp_path):
    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.executescript(LEGACY_SCHEMA)
    conn.commit()
    conn.close()
    return path


def test_fresh_db_is_at_current_version(tmp_path):
    with db.connect(tmp_path / "new.db") as conn:
        assert db.schema_version(conn) == db.SCHEMA_VERSION


def test_legacy_db_is_migrated_with_data_intact(legacy_path):
    with db.connect(legacy_path) as conn:
        assert db.schema_version(conn) == db.SCHEMA_VERSION
        battery = db.get_battery_by_id(conn, "B1")
        assert battery.label == "Blue" and battery.year is None
        session = db.get_discharge_session(conn, "S1")
        assert session.delivered_mAh == 16000
        assert session.end_reason is None and session.timeout_s is None
        rows = db.get_discharge_data(conn, "S1")
        assert len(rows) == 2
        assert rows[1]["wall_time"] is None and rows[1]["temp_ext_C"] is None


def test_migration_is_idempotent(legacy_path):
    with db.connect(legacy_path):
        pass
    with db.connect(legacy_path) as conn:
        assert db.schema_version(conn) == db.SCHEMA_VERSION
        assert len(db.get_discharge_data(conn, "S1")) == 2


def test_newer_schema_is_refused(tmp_path):
    path = tmp_path / "future.db"
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
    conn.close()
    with pytest.raises(RuntimeError, match="newer"):
        db.open_db(path)


def test_list_batteries_rejects_unknown_order(tmp_path):
    with db.connect(tmp_path / "x.db") as conn:
        with pytest.raises(ValueError):
            db.list_batteries(conn, order_by="label; DROP TABLE battery")


def test_v2_db_gains_beak_table(tmp_path):
    """A database from before Beak readings moves to v3 with its runs intact."""
    path = tmp_path / "v2.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    for migration in db.MIGRATIONS[:2]:
        migration(conn)
    conn.execute("PRAGMA user_version = 2")
    conn.execute("INSERT INTO battery (id, label, created_at, updated_at) VALUES ('B1', 'Blue', 't', 't')")
    conn.commit()
    conn.close()

    with db.connect(path) as conn:
        assert db.schema_version(conn) == db.SCHEMA_VERSION
        db.add_beak_reading(conn, "B1", resistance_mOhm=12.5)
        assert db.list_beak_readings(conn, "B1")[0].resistance_mOhm == 12.5
