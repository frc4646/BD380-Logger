"""Standard test and reference curve: measured medians, calculated shifts, Peukert check."""

from __future__ import annotations

import numpy as np
import pytest

from bd380 import db, reference

from .battery_model import batteries as _batteries
from .battery_model import discharge as _discharge
from .battery_model import ocv as _ocv
from .battery_model import record as _test


@pytest.fixture
def conn():
    connection = db.open_db(":memory:")
    yield connection
    connection.close()


# --- standard test and Peukert ---


def test_standard_test_settings():
    assert reference.STANDARD_TEST == (15.0, 11.0)
    assert reference.is_standard(15.0, 11.0)
    assert reference.is_standard(15.04, 10.96)  # device resolution is 0.1
    assert not reference.is_standard(10.0, 11.0)
    assert not reference.is_standard(None, 11.0)


def test_peukert_k_from_datasheet():
    assert reference.peukert_k(10.5) == pytest.approx(1.232)
    assert reference.peukert_k(11.0) == pytest.approx(1.288, abs=0.002)
    # Outside the fitted range it holds the end values rather than extrapolating.
    assert reference.peukert_k(12.0) == pytest.approx(1.302)


def test_scale_capacity_matches_fleet_projection():
    # Our median 10 A result, projected to the standard test.
    assert reference.scale_capacity(13.61, 10, 15, 11.0) == pytest.approx(12.10, abs=0.02)
    # Slower discharge gives more.
    assert reference.scale_capacity(10, 15, 10, 11.0) > 10


# --- measured curves ---


def test_measured_curve_is_the_fleet_median(conn):
    for bid, cap in zip(_batteries(conn), (15.0, 16.0, 17.0)):
        _test(conn, bid, 1, capacity_Ah=cap)
    middle = _discharge(16.0, 10.0, 60.0, 11.0)

    curve = reference.measured_curve(conn, 10.0, 11.0)

    assert curve.kind == "measured"
    assert curve.n_runs == 3
    assert curve.expected_Ah == pytest.approx(middle[-1][3] / 1000)
    assert curve.ah[-1] == pytest.approx(curve.expected_Ah)
    assert curve.volts[0] == pytest.approx(_ocv(0) - 0.6, abs=0.01)
    assert curve.volts[-1] == pytest.approx(11.0, abs=0.02)
    assert curve.median_mOhm == 60
    assert curve.description == "median of 3 runs"


def test_failing_battery_is_left_out_of_the_reference(conn):
    good = _batteries(conn, 3)
    for bid in good:
        _test(conn, bid, 1, capacity_Ah=16.0)
    dead = db.create_battery(conn, label="Dead", nominal_Ah=18)
    _test(conn, dead, 1, capacity_Ah=4.0)

    curve = reference.measured_curve(conn, 10.0, 11.0)

    assert curve.n_runs == 3
    assert curve.expected_Ah == pytest.approx(_discharge(16.0, 10, 60, 11.0)[-1][3] / 1000)


def test_measured_curve_needs_three_batteries(conn):
    for bid in _batteries(conn, 2):
        _test(conn, bid, 1)
    assert reference.measured_curve(conn, 10.0, 11.0) is None
    assert reference.reference_curve(conn, 10.0, 11.0) is None


def test_only_each_batterys_latest_full_test_counts(conn):
    b0, b1, b2 = _batteries(conn)
    _test(conn, b0, 1, capacity_Ah=20.0)  # superseded by day 2
    _test(conn, b0, 2, capacity_Ah=16.0)
    _test(conn, b1, 1, capacity_Ah=16.0)
    _test(conn, b2, 1, capacity_Ah=16.0)
    curve = reference.measured_curve(conn, 10.0, 11.0)
    assert curve.n_runs == 3
    assert curve.expected_Ah == pytest.approx(_discharge(16.0, 10, 60, 11.0)[-1][3] / 1000)


def test_retired_batteries_and_partial_runs_are_left_out(conn):
    b0, b1, b2 = _batteries(conn)
    _test(conn, b0, 1)
    _test(conn, b1, 1)
    _test(conn, b2, 1, status="aborted", end_reason="user_stop")
    assert reference.measured_curve(conn, 10.0, 11.0) is None

    b3 = db.create_battery(conn, label="Old", nominal_Ah=18)
    _test(conn, b3, 1)
    db.retire_battery(conn, b3)
    assert reference.measured_curve(conn, 10.0, 11.0) is None


# --- calculated curves ---


def test_calculated_curve_shifts_by_current_times_resistance(conn):
    for bid in _batteries(conn):
        _test(conn, bid, 1, capacity_Ah=16.0, current_A=10.0, r_mOhm=60)
    source = reference.measured_curve(conn, 10.0, 11.0)

    curve = reference.reference_curve(conn, 15.0, 11.0)

    assert curve.kind == "calculated"
    assert curve.source == (10.0, 11.0)
    assert curve.volts[0] == pytest.approx(source.volts[0] - 5 * 0.060)
    assert curve.volts[-1] == pytest.approx(11.0)
    assert np.all(curve.volts[:-1] > 11.0)
    # The model battery really is OCV − I·R, so the shift is exact.
    actual_15A = _discharge(16.0, 15.0, 60, 11.0)[-1][3] / 1000
    assert curve.expected_Ah == pytest.approx(actual_15A, rel=0.01)
    assert curve.peukert_Ah is not None
    assert curve.description == "calculated from 3 runs at 10 A to 11.0 V"
    assert curve.minutes()[-1] == pytest.approx(curve.expected_Ah / 15 * 60)


def test_measured_replaces_calculated_once_three_batteries_have_run(conn):
    batteries = _batteries(conn)
    for bid in batteries:
        _test(conn, bid, 1, current_A=10.0)
    assert reference.reference_curve(conn, 15.0, 11.0).kind == "calculated"

    for bid in batteries:
        _test(conn, bid, 2, current_A=15.0)
    curve = reference.reference_curve(conn, 15.0, 11.0)
    assert curve.kind == "measured"
    assert curve.source == (15.0, 11.0)


def test_disagreement_with_peukert_is_flagged(conn):
    # Runs that report far more resistance than they show: the shift model
    # then predicts much less than Peukert does.
    for bid in _batteries(conn):
        _test(conn, bid, 1, r_mOhm=60, reported_mOhm=150)
    curve = reference.reference_curve(conn, 15.0, 11.0)
    assert curve.uncertain
    assert curve.description.endswith("(estimate uncertain)")


def test_no_calculated_curve_when_it_would_extrapolate(conn):
    # From 10 A to 11.0 V we can't know where a gentler run reaches 10.5 V.
    for bid in _batteries(conn):
        _test(conn, bid, 1, current_A=10.0, cutoff_V=11.0)
    assert reference.calculated_curve(conn, 5.0, 10.5) is None


def test_energy_axis_integrates_voltage(conn):
    for bid in _batteries(conn):
        _test(conn, bid, 1)
    curve = reference.measured_curve(conn, 10.0, 11.0)
    wh = curve.wh()
    assert wh[0] == 0
    assert np.all(np.diff(wh) > 0)
    assert wh[-1] == pytest.approx(np.trapezoid(curve.volts, curve.ah))
    assert curve.volts_at(curve.ah[-1] / 2, curve.ah) is not None
    assert curve.volts_at(curve.ah[-1] + 1, curve.ah) is None
