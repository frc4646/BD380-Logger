"""Database layer tests using in-memory SQLite."""

from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest

from bd380 import db
from bd380.models import Battery, DischargeSession


@pytest.fixture
def conn():
    """In-memory database connection with schema initialized."""
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    db.init_schema(connection)
    yield connection
    connection.close()


class TestSchema:
    def test_init_schema_creates_tables(self, conn):
        """Schema initialization creates required tables."""
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = [row[0] for row in cursor.fetchall()]
        assert "battery" in tables
        assert "discharge_session" in tables

    def test_init_schema_is_idempotent(self, conn):
        """Calling init_schema multiple times doesn't error."""
        db.init_schema(conn)
        db.init_schema(conn)
        # Should not raise


class TestBattery:
    def test_create_battery_returns_ulid(self, conn):
        """create_battery returns a valid ULID."""
        battery_id = db.create_battery(conn, label="Test")
        assert len(battery_id) == 26
        assert battery_id.isalnum()

    def test_create_battery_with_all_fields(self, conn):
        """create_battery accepts all optional fields."""
        battery_id = db.create_battery(
            conn,
            label="#1",
            manufacturer="MK Battery",
            model="ES17-12",
            nominal_Ah=17.0,
            purchased_on="2024-01-15",
            notes="Test battery",
        )
        bat = db.get_battery_by_id(conn, battery_id)
        assert bat is not None
        assert bat.label == "#1"
        assert bat.manufacturer == "MK Battery"
        assert bat.model == "ES17-12"
        assert bat.nominal_Ah == 17.0
        assert bat.purchased_on == "2024-01-15"
        assert bat.notes == "Test battery"
        assert bat.retired_on is None

    def test_get_battery_by_label_case_insensitive(self, conn):
        """get_battery_by_label matches case-insensitively by default."""
        db.create_battery(conn, label="Blue")

        bat = db.get_battery_by_label(conn, "blue")
        assert bat is not None
        assert bat.label == "Blue"

        bat = db.get_battery_by_label(conn, "BLUE")
        assert bat is not None

    def test_get_battery_by_label_case_sensitive(self, conn):
        """get_battery_by_label can match case-sensitively."""
        db.create_battery(conn, label="Blue")

        bat = db.get_battery_by_label(conn, "blue", case_sensitive=True)
        assert bat is None

        bat = db.get_battery_by_label(conn, "Blue", case_sensitive=True)
        assert bat is not None

    def test_resolve_battery_by_id(self, conn):
        """resolve_battery finds battery by ULID."""
        battery_id = db.create_battery(conn, label="Test")

        bat = db.resolve_battery(conn, battery_id)
        assert bat is not None
        assert bat.id == battery_id

    def test_resolve_battery_by_label(self, conn):
        """resolve_battery finds battery by label."""
        db.create_battery(conn, label="#1")

        bat = db.resolve_battery(conn, "#1")
        assert bat is not None
        assert bat.label == "#1"

    def test_resolve_battery_not_found(self, conn):
        """resolve_battery returns None for unknown input."""
        bat = db.resolve_battery(conn, "nonexistent")
        assert bat is None

    def test_list_batteries_excludes_retired_by_default(self, conn):
        """list_batteries excludes retired batteries by default."""
        id1 = db.create_battery(conn, label="Active")
        id2 = db.create_battery(conn, label="Retired")
        db.retire_battery(conn, id2)

        batteries = db.list_batteries(conn)
        assert len(batteries) == 1
        assert batteries[0].label == "Active"

    def test_list_batteries_includes_retired(self, conn):
        """list_batteries can include retired batteries."""
        db.create_battery(conn, label="Active")
        id2 = db.create_battery(conn, label="Retired")
        db.retire_battery(conn, id2)

        batteries = db.list_batteries(conn, include_retired=True)
        assert len(batteries) == 2

    def test_retire_battery_sets_retired_on(self, conn):
        """retire_battery sets retired_on timestamp."""
        battery_id = db.create_battery(conn, label="Test")

        bat = db.get_battery_by_id(conn, battery_id)
        assert bat.retired_on is None

        db.retire_battery(conn, battery_id)

        bat = db.get_battery_by_id(conn, battery_id)
        assert bat.retired_on is not None

    def test_update_battery(self, conn):
        """update_battery updates specified fields."""
        battery_id = db.create_battery(conn, label="Test")

        db.update_battery(conn, battery_id, notes="Updated notes", nominal_Ah=18.0)

        bat = db.get_battery_by_id(conn, battery_id)
        assert bat.notes == "Updated notes"
        assert bat.nominal_Ah == 18.0


class TestDischargeSession:
    def test_create_session_returns_ulid(self, conn):
        """create_discharge_session returns a valid ULID."""
        session_id = db.create_discharge_session(conn)
        assert len(session_id) == 26
        assert session_id.isalnum()

    def test_create_session_with_battery(self, conn):
        """create_discharge_session can associate a battery."""
        battery_id = db.create_battery(conn, label="Test")
        session_id = db.create_discharge_session(conn, battery_id=battery_id)

        sess = db.get_discharge_session(conn, session_id)
        assert sess is not None
        assert sess.battery_id == battery_id
        assert sess.status == "active"

    def test_create_session_without_battery(self, conn):
        """create_discharge_session works without a battery."""
        session_id = db.create_discharge_session(conn)

        sess = db.get_discharge_session(conn, session_id)
        assert sess is not None
        assert sess.battery_id is None

    def test_create_session_with_settings(self, conn):
        """create_discharge_session stores discharge settings."""
        session_id = db.create_discharge_session(
            conn,
            cutoff_V=10.5,
            current_A=1.5,
            device_address="AA:BB:CC:DD:EE:FF",
            log_path="/tmp/test.jsonl",
        )

        sess = db.get_discharge_session(conn, session_id)
        assert sess.cutoff_V == 10.5
        assert sess.current_A == 1.5
        assert sess.device_address == "AA:BB:CC:DD:EE:FF"
        assert sess.log_path == "/tmp/test.jsonl"

    def test_complete_session(self, conn):
        """complete_discharge_session updates final values."""
        session_id = db.create_discharge_session(conn)

        db.complete_discharge_session(
            conn,
            session_id,
            delivered_mAh=16500,
            delivered_mWh=198000,
            final_mOhm=15,
            final_voltage_mV=10500,
            duration_s=3600,
            sample_count=3600,
        )

        sess = db.get_discharge_session(conn, session_id)
        assert sess.status == "completed"
        assert sess.delivered_mAh == 16500
        assert sess.delivered_mWh == 198000
        assert sess.final_mOhm == 15
        assert sess.final_voltage_mV == 10500
        assert sess.duration_s == 3600
        assert sess.sample_count == 3600
        assert sess.ended_at is not None

    def test_complete_session_aborted(self, conn):
        """complete_discharge_session can mark as aborted."""
        session_id = db.create_discharge_session(conn)

        db.complete_discharge_session(conn, session_id, status="aborted")

        sess = db.get_discharge_session(conn, session_id)
        assert sess.status == "aborted"

    def test_list_sessions_for_battery(self, conn):
        """list_sessions_for_battery returns sessions newest first."""
        battery_id = db.create_battery(conn, label="Test")

        s1 = db.create_discharge_session(conn, battery_id=battery_id)
        s2 = db.create_discharge_session(conn, battery_id=battery_id)
        s3 = db.create_discharge_session(conn, battery_id=battery_id)

        sessions = db.list_sessions_for_battery(conn, battery_id)
        assert len(sessions) == 3
        # Newest first (s3 created last)
        assert sessions[0].id == s3
        assert sessions[2].id == s1

    def test_list_sessions_for_battery_with_limit(self, conn):
        """list_sessions_for_battery respects limit."""
        battery_id = db.create_battery(conn, label="Test")

        for _ in range(5):
            db.create_discharge_session(conn, battery_id=battery_id)

        sessions = db.list_sessions_for_battery(conn, battery_id, limit=2)
        assert len(sessions) == 2

    def test_get_latest_session_for_battery(self, conn):
        """get_latest_session_for_battery returns most recent."""
        battery_id = db.create_battery(conn, label="Test")

        db.create_discharge_session(conn, battery_id=battery_id)
        db.create_discharge_session(conn, battery_id=battery_id)
        latest_id = db.create_discharge_session(conn, battery_id=battery_id)

        latest = db.get_latest_session_for_battery(conn, battery_id)
        assert latest is not None
        assert latest.id == latest_id

    def test_get_latest_session_no_sessions(self, conn):
        """get_latest_session_for_battery returns None if no sessions."""
        battery_id = db.create_battery(conn, label="Test")

        latest = db.get_latest_session_for_battery(conn, battery_id)
        assert latest is None


class TestUtility:
    def test_utcnow_iso_format(self):
        """utcnow_iso returns ISO8601 format with Z suffix."""
        ts = db.utcnow_iso()
        # Should end with Z
        assert ts.endswith("Z")
        # Should parse as datetime
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        assert dt.tzinfo is not None

    def test_get_default_db_path_is_absolute(self):
        """get_default_db_path returns an absolute path."""
        path = db.get_default_db_path()
        assert path.is_absolute()
        assert path.name == "bd380.db"


class TestSessionHelpers:
    def _session(self, conn, battery_id, started_at, **finish):
        sid = db.create_discharge_session(conn, battery_id=battery_id, started_at=started_at)
        if finish:
            db.complete_discharge_session(conn, sid, **finish)
        return sid

    def test_previous_full_test_skips_partial_runs(self, conn):
        bid = db.create_battery(conn, label="A")
        full = self._session(conn, bid, "2026-01-01T00:00:00Z", end_reason="cutoff", delivered_mAh=16000)
        legacy = self._session(conn, bid, "2026-01-02T00:00:00Z", delivered_mAh=15000)  # no end_reason
        self._session(conn, bid, "2026-01-03T00:00:00Z", end_reason="user_stop")
        self._session(conn, bid, "2026-01-04T00:00:00Z", end_reason="cutoff", status="aborted")
        current = self._session(conn, bid, "2026-01-05T00:00:00Z", end_reason="cutoff")

        assert db.get_previous_full_test(conn, bid, exclude_id=current).id == legacy
        assert db.get_previous_full_test(conn, bid, before="2026-01-02T00:00:00Z").id == full
        assert db.get_previous_full_test(conn, "nope") is None

    def test_update_session_notes(self, conn):
        sid = db.create_discharge_session(conn)
        db.update_session_notes(conn, sid, "warm room")
        assert db.get_discharge_session(conn, sid).notes == "warm room"
        db.update_session_notes(conn, sid, "")
        assert db.get_discharge_session(conn, sid).notes is None
