"""Recorder database integration tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from bd380 import db
from bd380.protocol import Sample
from bd380.recorder import Recorder


@pytest.fixture
def tmp_db(tmp_path):
    """Temporary database file."""
    return tmp_path / "test.db"


@pytest.fixture
def tmp_out(tmp_path):
    """Temporary output path."""
    return tmp_path / "session.jsonl"


class TestRecorderDbIntegration:
    def test_recorder_creates_session_on_enter(self, tmp_db, tmp_out):
        """Recorder creates discharge_session row on __enter__."""
        with Recorder(tmp_out, db_path=tmp_db) as rec:
            session_id = rec.session_id
            assert session_id is not None

        with db.connect(tmp_db) as conn:
            sess = db.get_discharge_session(conn, session_id)
            assert sess is not None
            assert sess.status == "completed"

    def test_recorder_with_battery_id(self, tmp_db, tmp_out):
        """Recorder associates session with battery_id."""
        with db.connect(tmp_db) as conn:
            battery_id = db.create_battery(conn, label="Test")
            conn.commit()

        with Recorder(tmp_out, battery_id=battery_id, db_path=tmp_db):
            pass

        with db.connect(tmp_db) as conn:
            sessions = db.list_sessions_for_battery(conn, battery_id)
            assert len(sessions) == 1

    def test_recorder_stores_final_sample_values(self, tmp_db, tmp_out):
        """Recorder stores final sample values on exit."""
        with Recorder(tmp_out, db_path=tmp_db) as rec:
            # Write some samples
            rec.write(Sample(t=0.0, capacity_mAh=0, energy_mWh=0))
            rec.write(Sample(t=60.0, capacity_mAh=500, energy_mWh=6000))
            rec.write(Sample(
                t=120.0,
                capacity_mAh=1000,
                energy_mWh=12000,
                resistance_mOhm=15,
                voltage_mV=11500,
                elapsed_s=120,
            ))
            session_id = rec.session_id

        with db.connect(tmp_db) as conn:
            sess = db.get_discharge_session(conn, session_id)
            assert sess.delivered_mAh == 1000
            assert sess.delivered_mWh == 12000
            assert sess.final_mOhm == 15
            assert sess.final_voltage_mV == 11500
            assert sess.duration_s == 120
            assert sess.sample_count == 3

    def test_recorder_marks_aborted_on_exception(self, tmp_db, tmp_out):
        """Recorder marks session as aborted on exception."""
        session_id = None
        try:
            with Recorder(tmp_out, db_path=tmp_db) as rec:
                session_id = rec.session_id
                raise ValueError("Test error")
        except ValueError:
            pass

        with db.connect(tmp_db) as conn:
            sess = db.get_discharge_session(conn, session_id)
            assert sess.status == "aborted"

    def test_recorder_no_db_mode(self, tmp_out):
        """Recorder works without database when db_path=False."""
        with Recorder(tmp_out, db_path=False) as rec:
            rec.write(Sample(t=0.0))
            assert rec.session_id is None

    def test_recorder_stores_settings(self, tmp_db, tmp_out):
        """Recorder stores discharge settings in session."""
        with Recorder(
            tmp_out,
            device_address="AA:BB:CC:DD:EE:FF",
            cutoff_V=10.5,
            current_A=1.5,
            db_path=tmp_db,
        ) as rec:
            session_id = rec.session_id

        with db.connect(tmp_db) as conn:
            sess = db.get_discharge_session(conn, session_id)
            assert sess.device_address == "AA:BB:CC:DD:EE:FF"
            assert sess.cutoff_V == 10.5
            assert sess.current_A == 1.5

    def test_recorder_stores_log_path(self, tmp_db, tmp_out):
        """Recorder stores log file path in session."""
        with Recorder(tmp_out, db_path=tmp_db) as rec:
            session_id = rec.session_id

        with db.connect(tmp_db) as conn:
            sess = db.get_discharge_session(conn, session_id)
            assert sess.log_path == str(tmp_out)
