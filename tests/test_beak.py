"""Battery Beak readings."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

from bd380 import db


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    db.init_schema(connection)
    yield connection
    connection.close()


@pytest.fixture
def battery(conn):
    return db.create_battery(conn, label="Blue")


class TestBeakReadings:
    def test_local_time_is_stored_as_utc(self, conn, battery):
        local = datetime(2026, 12, 1, 18, 30)  # naive = local time
        db.add_beak_reading(conn, battery, taken_at=local, voltage_V=12.8)
        stored = db.list_beak_readings(conn, battery)[0].taken_at
        expected = local.astimezone().astimezone(timezone.utc)
        assert datetime.fromisoformat(stored.replace("Z", "+00:00")) == expected

    def test_deleting_battery_removes_its_readings(self, conn, battery):
        db.add_beak_reading(conn, battery, voltage_V=12.8)
        conn.execute("DELETE FROM battery WHERE id = ?", (battery,))
        assert conn.execute("SELECT COUNT(*) FROM beak_reading").fetchone()[0] == 0

    def test_partial_reading(self, conn, battery):
        db.add_beak_reading(conn, battery, resistance_mOhm=14.0)
        r = db.list_beak_readings(conn, battery)[0]
        assert r.resistance_mOhm == 14.0
        assert r.voltage_V is None and r.soc_pct is None and r.status is None

    def test_full_reading_and_latest(self, conn, battery):
        db.add_beak_reading(conn, battery, taken_at="2026-12-01T10:00:00Z", resistance_mOhm=15.0)
        db.add_beak_reading(
            conn, battery, taken_at="2026-12-03T10:00:00Z",
            voltage_V=13.516, resistance_mOhm=16.0, soc_pct=130, status="Good", notes="after charge",
        )
        latest = db.latest_beak_readings(conn)[battery]
        assert (latest.voltage_V, latest.resistance_mOhm, latest.soc_pct, latest.status) == (
            13.516, 16.0, 130, "Good",
        )
        assert latest.notes == "after charge"

    def test_statuses_entered_so_far(self, conn, battery):
        db.add_beak_reading(conn, battery, status="Good")
        db.add_beak_reading(conn, battery, status="Good")
        db.add_beak_reading(conn, battery, resistance_mOhm=20.0)
        assert db.beak_statuses(conn) == ["Good"]

    def test_no_readings(self, conn, battery):
        assert db.latest_beak_readings(conn) == {}
        assert db.list_beak_readings(conn, battery) == []
