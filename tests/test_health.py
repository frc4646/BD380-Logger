"""Battery health: Match / Practice / Retire against the reference curve."""

from __future__ import annotations

import pytest

from bd380 import db, health, reference

from .battery_model import batteries, delivered_Ah, record


@pytest.fixture
def conn():
    connection = db.open_db(":memory:")
    yield connection
    connection.close()


def _run(conn, battery_id, day, mAh, *, status="completed", end_reason="cutoff"):
    """A session without samples, for tests that only look at session rows."""
    sid = db.create_discharge_session(
        conn, battery_id=battery_id, current_A=10.0, cutoff_V=11.0,
        started_at=f"2026-01-{day:02d}T10:00:00Z",
    )
    db.complete_discharge_session(
        conn, sid, delivered_mAh=mAh, delivered_mWh=mAh * 12, final_mOhm=60,
        duration_s=3600, status=status, end_reason=end_reason,
    )
    return sid


def _fleet(conn, *capacities, **kwargs):
    """One model battery per capacity, each with one test; returns their ids."""
    ids = batteries(conn, len(capacities))
    for bid, cap in zip(ids, capacities):
        record(conn, bid, 1, capacity_Ah=cap, **kwargs)
    return ids


def _by_label(conn):
    return {h.battery.label: h for h in health.all_battery_health(conn)}


# --- which tests count ---


def test_untested(conn):
    db.create_battery(conn, label="A", nominal_Ah=18)
    assert _by_label(conn)["A"].rating == health.UNTESTED


def test_only_full_tests_count(conn):
    bid = db.create_battery(conn, label="A", nominal_Ah=18)
    _run(conn, bid, 1, 13000)
    _run(conn, bid, 2, 5000, end_reason="user_stop")
    _run(conn, bid, 3, 9000, status="aborted", end_reason="disconnected")
    _run(conn, bid, 4, 12000, end_reason="timeout")
    assert [t.delivered_mAh for t in db.list_full_tests(conn, bid)] == [13000]


def test_legacy_completed_sessions_count(conn):
    bid = db.create_battery(conn, label="A", nominal_Ah=18)
    _run(conn, bid, 1, 13000, end_reason=None)
    assert len(db.list_full_tests(conn, bid)) == 1


# --- capacity against the reference ---


def test_healthy_fleet_is_match(conn):
    _fleet(conn, 15.8, 16.0, 16.2)
    rows = _by_label(conn)
    assert {h.rating for h in rows.values()} == {health.MATCH}
    assert rows["B1"].pct_of_reference == pytest.approx(100)
    rating, reasons = rows["B1"].assess()
    assert reasons[0].startswith("Capacity 100% of the reference")


def test_capacity_thresholds(conn):
    _fleet(conn, 16.0, 16.0, 16.0, 14.0, 12.8, 10.5)  # reference: the 16 Ah batteries
    rows = _by_label(conn)
    assert rows["B0"].rating == health.MATCH
    assert rows["B3"].pct_of_reference == pytest.approx(87.5, abs=0.5)
    assert rows["B3"].rating == health.MATCH
    assert rows["B4"].pct_of_reference == pytest.approx(80, abs=0.5)
    assert rows["B4"].rating == health.PRACTICE
    assert rows["B5"].pct_of_reference < health.RETIRE_PCT
    assert rows["B5"].rating == health.RETIRE


def test_rating_for_pct_boundaries():
    assert health.rating_for_pct(health.MATCH_PCT) == health.MATCH
    assert health.rating_for_pct(health.MATCH_PCT - 0.1) == health.PRACTICE
    assert health.rating_for_pct(health.RETIRE_PCT) == health.PRACTICE
    assert health.rating_for_pct(health.RETIRE_PCT - 0.1) == health.RETIRE


def test_dead_battery_retires_without_skewing_the_others(conn):
    _fleet(conn, 16.0, 16.0, 16.0, 3.0)
    rows = _by_label(conn)
    assert rows["B3"].rating == health.RETIRE
    assert rows["B0"].pct_of_reference == pytest.approx(100)


# --- voltage sag ---


def test_sag_makes_a_full_capacity_battery_practice_only(conn):
    ids = _fleet(conn, 16.0, 16.0, 16.0)
    weak = db.create_battery(conn, label="Saggy", nominal_Ah=18)
    record(conn, weak, 1, capacity_Ah=16.0, r_mOhm=90)  # 30 mΩ more than the rest
    h = _by_label(conn)["Saggy"]
    assert h.pct_of_reference >= health.MATCH_PCT  # capacity alone would be Match
    assert h.sag_V > health.SAG_LIMIT_V
    rating, reasons = h.assess()
    assert rating == health.PRACTICE
    assert any("sags" in r for r in reasons)
    assert _by_label(conn)["B0"].sag_V == pytest.approx(0, abs=0.01)
    assert len(ids) == 3


def test_lower_capacity_alone_is_not_sag(conn):
    # Same resistance, less capacity: rated on capacity, not double-counted as sag.
    _fleet(conn, 16.0, 16.0, 16.0, 13.0)
    assert _by_label(conn)["B3"].sag_V == pytest.approx(0, abs=0.02)


# --- tests at other settings ---


def test_old_10A_tests_are_rated_and_shown_on_the_standard_scale(conn):
    _fleet(conn, 16.0, 16.0, 16.0, 14.0)
    h = _by_label(conn)["B3"]
    standard = h.refs.standard
    assert standard.kind == "calculated"
    assert not h.rated_on_standard
    assert h.standard_Ah == pytest.approx(h.pct_of_reference / 100 * standard.expected_Ah)
    assert any("on the standard test" in r for r in h.assess()[1])


def test_standard_tests_are_rated_directly(conn):
    _fleet(conn, 16.0, 16.0, 16.0, current_A=15.0)
    h = _by_label(conn)["B0"]
    assert h.rated_on_standard
    assert h.reference.kind == "measured"
    assert not any("on the standard test" in r for r in h.assess()[1])


def test_settings_with_no_reference_are_not_rated(conn):
    _fleet(conn, 16.0, 16.0, 16.0)
    odd = db.create_battery(conn, label="Odd", nominal_Ah=18)
    record(conn, odd, 1, current_A=1.0, cutoff_V=10.5)  # can't be calculated from 10 A
    rating, reasons = _by_label(conn)["Odd"].assess()
    assert rating == health.UNRATED
    assert reasons[0].startswith("No reference for 1 A to 10.5 V")


def test_rated_on_latest_test_with_a_reference(conn):
    ids = _fleet(conn, 16.0, 16.0, 16.0)
    record(conn, ids[0], 5, current_A=1.0, cutoff_V=10.5)  # newer, but no reference
    h = _by_label(conn)["B0"]
    assert h.rated_test.current_A == 10.0
    assert h.rating == health.MATCH
    assert any("rated on an earlier one" in r for r in h.assess()[1])


def test_retired_batteries_are_not_listed_or_part_of_the_reference(conn):
    ids = _fleet(conn, 16.0, 16.0, 16.0, 20.0)
    db.retire_battery(conn, ids[3])
    assert "B3" not in _by_label(conn)
    assert _by_label(conn)["B0"].reference.n_runs == 3
    everyone = health.all_battery_health(conn, include_retired=True)
    assert len(everyone) == 4


# --- warnings ---


def test_resistance_rise_is_a_warning(conn):
    ids = _fleet(conn, 16.0, 16.0, 16.0)
    record(conn, ids[0], 2, reported_mOhm=95)  # 60 → 95 mΩ: +58 %
    h = _by_label(conn)["B0"]
    assert h.rating == health.MATCH  # the run itself was fine
    assert any("resistance up 58%" in w for w in h.warnings)


def test_drop_since_previous_test_is_a_warning(conn):
    ids = _fleet(conn, 16.0, 16.0, 16.0)
    record(conn, ids[0], 2, capacity_Ah=15.5)  # −3 %: within run-to-run scatter
    assert _by_label(conn)["B0"].warnings == []
    record(conn, ids[0], 3, capacity_Ah=13.8)  # −11 % since the previous test
    h = _by_label(conn)["B0"]
    assert h.change_pct == pytest.approx(
        (delivered_Ah(13.8) - delivered_Ah(15.5)) / delivered_Ah(15.5) * 100)
    assert any("since the previous test" in w for w in h.warnings)
    assert h.rating == health.MATCH  # 86 % of the reference
    record(conn, ids[1], 3, current_A=15.0)  # different settings: not a drop
    assert _by_label(conn)["B1"].change_pct is None


def _rest_sample(conn, sid, volts):
    """Add the BD380's 0 s sample: resting voltage, before the load comes on."""
    conn.execute("UPDATE discharge_data SET elapsed_s = elapsed_s + 1 WHERE session_id = ?", (sid,))
    db.insert_discharge_data(conn, sid, elapsed_s=0.0, voltage_mV=round(volts * 1000),
                             current_mA=100, capacity_mAh=0, energy_mWh=0)


def test_start_voltage_is_the_resting_first_sample(conn):
    ids = _fleet(conn, 16.0, 16.0, 16.0)
    _rest_sample(conn, db.list_full_tests(conn, ids[0])[0].id, 13.25)
    h = _by_label(conn)
    test = h["B0"].latest
    assert h["B0"].start_V[test.id] == pytest.approx(13.25)
    assert h["B0"].started_full(test) is True
    assert h["B0"].warnings == []
    # The model's first sample is already under load: no resting reading, no verdict.
    assert h["B1"].latest.id not in h["B1"].start_V
    assert h["B1"].started_full(h["B1"].latest) is None


def test_low_start_voltage_is_a_warning(conn):
    ids = _fleet(conn, 16.0, 16.0, 16.0)
    sid = record(conn, ids[0], 2)
    _rest_sample(conn, sid, 12.55)
    h = health.battery_health(conn, db.get_battery_by_id(conn, ids[0]))
    assert h.started_full(h.latest) is False
    assert any("12.55 V" in w and "fully charged" in w for w in h.warnings)
    assert h.rating == health.MATCH  # a warning, not a rating change


def test_battery_health_single(conn):
    ids = _fleet(conn, 16.0, 16.0, 16.0, 3.0)
    h = health.battery_health(conn, db.get_battery_by_id(conn, ids[3]))
    assert h.rating == health.RETIRE


def test_list_unassigned_sessions(conn):
    bid = db.create_battery(conn, label="A")
    _run(conn, bid, 1, 13000)
    loose = _run(conn, None, 2, 12000)
    assert [s.id for s in db.list_unassigned_sessions(conn)] == [loose]


def test_every_rating_has_a_gui_color():
    from bd380.gui.formatting import RATING_COLORS

    assert set(health.RATING_LABELS) <= set(RATING_COLORS)


def test_reference_settings_helpers_are_shared():
    assert health.describe is reference.describe
    assert health.conditions_of is reference.conditions_of


def test_verdict_combines_capacity_and_sag():
    assert health.verdict(100, None) == health.MATCH
    assert health.verdict(100, health.SAG_LIMIT_V) == health.MATCH  # at the limit is fine
    assert health.verdict(100, health.SAG_LIMIT_V + 0.01) == health.PRACTICE
    assert health.verdict(60, 0.5) == health.RETIRE  # sag never improves a rating
