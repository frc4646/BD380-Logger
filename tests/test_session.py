"""SessionRecorder state-machine tests."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from bd380 import db
from bd380.protocol import Sample, State
from bd380.recorder import RawLog
from bd380.session import (
    APP_CLOSED,
    CUTOFF,
    DEVICE_STOP,
    DISCONNECTED,
    TIMEOUT,
    USER_STOP,
    SessionEnded,
    SessionRecorder,
    SessionStarted,
)

T0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
ADDR = "AA:BB:CC:DD:EE:FF"


class Clocks:
    """Monotonic + wall clocks advanced together."""

    def __init__(self) -> None:
        self.t = 0.0

    def mono(self) -> float:
        return self.t

    def wall(self) -> datetime:
        return T0 + timedelta(seconds=self.t)


@pytest.fixture
def conn(tmp_path):
    c = db.open_db(tmp_path / "test.db")
    yield c
    c.close()


@pytest.fixture
def clocks():
    return Clocks()


def make_recorder(conn, clocks, **kw) -> SessionRecorder:
    kw.setdefault("device_address", ADDR)
    return SessionRecorder(conn, clock=clocks.mono, wall_clock=clocks.wall, **kw)


def dis(elapsed: int, voltage_mV: int = 12000, **kw) -> Sample:
    """A discharging sample at 2 A."""
    return Sample(
        t=float(elapsed), state=State.DISCHARGING, elapsed_s=elapsed, voltage_mV=voltage_mV,
        current_mA=2000, capacity_mAh=elapsed * 2000 // 3600, energy_mWh=elapsed * 24000 // 3600,
        resistance_mOhm=18, temp_C=25, temp_ext_C=21, cutoff_V=10.5, setpoint_A=2.0, **kw,
    )


def idle(elapsed: int = 0, voltage_mV: int = 12600) -> Sample:
    return Sample(t=0.0, state=State.IDLE, elapsed_s=elapsed, voltage_mV=voltage_mV,
                  cutoff_V=10.5, setpoint_A=2.0)


def run(rec: SessionRecorder, clocks: Clocks, samples: list[Sample]) -> list:
    """Feed samples one second apart; return non-None events."""
    events = []
    for s in samples:
        e = rec.on_sample(s)
        if e is not None:
            events.append(e)
        clocks.t += 1
    return events


class TestLifecycle:
    def test_idle_samples_do_not_start_session(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        assert run(rec, clocks, [idle(), idle()]) == []
        assert not rec.active
        assert db.list_all_sessions(conn) == []

    def test_discharge_to_cutoff(self, conn, clocks):
        rec = make_recorder(conn, clocks, battery_id=None, timeout_s=14400)
        events = run(rec, clocks, [idle(), dis(0), dis(1, 11000), dis(2, 10600), idle(2, 11400)])

        assert isinstance(events[0], SessionStarted) and not events[0].resumed
        assert isinstance(events[1], SessionEnded)
        s = events[1].session
        assert s.status == "completed"
        assert s.end_reason == CUTOFF
        assert s.sample_count == 3
        assert s.final_voltage_mV == 10600
        assert s.duration_s == 2
        assert s.cutoff_V == 10.5 and s.current_A == 2.0 and s.timeout_s == 14400
        assert not rec.active

    def test_every_sample_is_stored_with_metadata(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0), dis(1), dis(2)])
        rows = db.get_discharge_data(conn, rec.session_id)
        assert [r["elapsed_s"] for r in rows] == [0, 1, 2]
        assert rows[0]["wall_time"] == "2026-12-01T12:00:00Z"
        assert rows[0]["state"] == State.DISCHARGING
        assert rows[0]["temp_ext_C"] == 21

    def test_commits_on_interval(self, conn, clocks, tmp_path):
        rec = make_recorder(conn, clocks, commit_interval_s=2.0)
        run(rec, clocks, [dis(0), dis(1), dis(2), dis(3)])
        other = db.open_db(tmp_path / "test.db")
        try:
            assert db.get_discharge_data_count(other, rec.session_id) >= 3
        finally:
            other.close()

    def test_user_stop(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0), dis(1, 12000)])
        rec.request_stop()
        (ended,) = run(rec, clocks, [idle(1)])
        assert ended.session.end_reason == USER_STOP
        assert ended.session.status == "completed"

    def test_timeout(self, conn, clocks):
        rec = make_recorder(conn, clocks, timeout_s=600)
        _, ended = run(rec, clocks, [dis(598), dis(599), dis(600), idle(600)])
        assert ended.session.end_reason == TIMEOUT

    def test_stopped_on_device(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        _, ended = run(rec, clocks, [dis(100, 12200), idle(100)])
        assert ended.session.end_reason == DEVICE_STOP

    def test_missed_end_assumes_cutoff_and_uses_device_totals(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        end = idle(900, voltage_mV=11400)
        end.capacity_mAh, end.energy_mWh = 500, 6000
        _, ended = run(rec, clocks, [dis(100, 12200), end])
        assert ended.session.end_reason == CUTOFF
        assert ended.session.delivered_mAh == 500
        assert ended.session.delivered_mWh == 6000
        assert ended.session.duration_s == 900

    def test_device_totals_ignored_if_reset(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        _, ended = run(rec, clocks, [dis(0), dis(1800, 11000), idle(0)])
        assert ended.session.delivered_mAh == 1000
        assert ended.session.duration_s == 1800

    def test_abort(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0), dis(1)])
        ended = rec.abort(DISCONNECTED)
        assert ended.session.status == "aborted"
        assert ended.session.end_reason == DISCONNECTED
        assert rec.abort(DISCONNECTED) is None

    def test_settings_come_from_device(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        s = dis(0)
        s.setpoint_A, s.cutoff_V = 3.0, 11.0
        run(rec, clocks, [s])
        session = db.get_discharge_session(conn, rec.session_id)
        assert session.current_A == 3.0 and session.cutoff_V == 11.0

    def test_battery_assignment(self, conn, clocks):
        battery_id = db.create_battery(conn, label="B1")
        rec = make_recorder(conn, clocks, battery_id=battery_id)
        run(rec, clocks, [dis(0)])
        assert db.get_discharge_session(conn, rec.session_id).battery_id == battery_id

    def test_late_join_backdates_start(self, conn, clocks):
        clocks.t = 1000
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(600)])
        session = db.get_discharge_session(conn, rec.session_id)
        assert session.started_at == "2026-12-01T12:06:40Z"  # T0 + 1000 s - 600 s


    def test_requested_start_uses_request_time(self, conn, clocks):
        clocks.t = 100
        rec = make_recorder(conn, clocks)
        rec.request_start()
        clocks.t = 102
        run(rec, clocks, [dis(900)])  # e.g. a slow first poll
        session = db.get_discharge_session(conn, rec.session_id)
        assert session.started_at == "2026-12-01T12:01:40Z"  # T0 + 100 s


class TestLinkLossAndResume:
    def test_link_lost_keeps_session_open(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0), dis(1)])
        sid = rec.session_id
        rec.on_link_lost()
        clocks.t += 30
        events = run(rec, clocks, [dis(33), dis(34)])
        assert events == []
        assert rec.session_id == sid
        assert db.get_discharge_data_count(conn, sid) == 4

    def test_resume_after_app_restart(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0), dis(1), dis(2)])
        sid = rec.session_id
        rec.close(abort_reason=APP_CLOSED)

        clocks.t += 60  # app restarted a minute later; device kept going
        rec2 = make_recorder(conn, clocks)
        (started,) = run(rec2, clocks, [dis(63)])
        assert started.session_id == sid and started.resumed
        assert db.get_discharge_session(conn, sid).status == "active"

        (ended,) = run(rec2, clocks, [dis(64, 10600), idle(64)])
        assert ended.session.id == sid
        assert ended.session.end_reason == CUTOFF
        assert ended.session.sample_count == 5

    def test_no_resume_for_a_new_discharge(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0), dis(500)])
        sid = rec.session_id
        rec.close(abort_reason=APP_CLOSED)

        clocks.t += 3600
        rec2 = make_recorder(conn, clocks)
        (started,) = run(rec2, clocks, [dis(5)])
        assert not started.resumed and started.session_id != sid

    def test_no_resume_after_completed_session(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0), dis(1, 10500), idle(1)])
        rec2 = make_recorder(conn, clocks)
        (started,) = run(rec2, clocks, [dis(3)])
        assert not started.resumed

    def test_no_resume_for_other_device(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0)])
        rec.close(abort_reason=APP_CLOSED)
        rec2 = make_recorder(conn, clocks, device_address="11:22:33:44:55:66")
        (started,) = run(rec2, clocks, [dis(2)])
        assert not started.resumed


class TestOrphanRecovery:
    def test_stale_active_session_is_closed_from_data(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0), dis(1), dis(2, 11900)])
        rec.commit()
        sid = rec.session_id  # simulate crash: never closed

        recovered = db.recover_orphaned_sessions(conn, now=clocks.wall() + timedelta(minutes=10))
        assert recovered == [sid]
        s = db.get_discharge_session(conn, sid)
        assert s.status == "interrupted"
        assert s.end_reason == "interrupted"
        assert s.sample_count == 3
        assert s.final_voltage_mV == 11900
        assert s.ended_at == "2026-12-01T12:00:02Z"

    def test_recent_active_session_is_left_alone(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0), dis(1)])
        rec.commit()
        assert db.recover_orphaned_sessions(conn, now=clocks.wall()) == []
        assert db.get_discharge_session(conn, rec.session_id).status == "active"

    def test_interrupted_session_can_be_resumed(self, conn, clocks):
        rec = make_recorder(conn, clocks)
        run(rec, clocks, [dis(0), dis(1)])
        rec.commit()
        sid = rec.session_id
        clocks.t += 300
        db.recover_orphaned_sessions(conn, now=clocks.wall())
        rec2 = make_recorder(conn, clocks)
        (started,) = run(rec2, clocks, [dis(302)])
        assert started.resumed and started.session_id == sid


def test_raw_log_records_every_sample(conn, clocks, tmp_path):
    path = tmp_path / "raw.jsonl"
    rec = make_recorder(conn, clocks, raw_log=RawLog(path))
    run(rec, clocks, [idle(), dis(0), idle(0)])
    rec.close()
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert lines[0]["type"] == "header"
    assert [line["state"] for line in lines[1:]] == [2, 1, 2]
    assert lines[1]["wall_time"] == "2026-12-01T12:00:00Z"
    assert db.get_discharge_session(conn, db.list_all_sessions(conn)[0].id).log_path == str(path)
