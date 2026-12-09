"""The standard test and its reference ("ideal") discharge curve.

Standard test
-------------
Every battery is judged on the same run: **15 A to 11.0 V**. A healthy FRC
battery takes about 50 minutes, and 15 A is closer to match stress than the
slow rates on the label, so differences in internal resistance show up.

Reference curve
---------------
What a typical healthy battery in our fleet does on a given test, as voltage
against delivered Ah. Two sources, in order of preference:

* **Measured** — the median of the latest full test at those settings for each
  active battery, once at least ``MIN_FLEET`` batteries have one. Runs far
  below the rest (under ``REFERENCE_FLOOR_PCT`` of the median) are left out, so
  a dead battery can't skew it. Each
  run is normalised to its own capacity before taking the median, so the
  shape is a typical shape, and it is then stretched to the median capacity.

* **Calculated** — from the best-covered *other* test settings. Under load the
  terminal voltage is roughly ``V = OCV(state of charge) − I·R``, so a run at
  a different current follows the same curve shifted by ``ΔI·R``, using the
  median internal resistance the BD380 measured on those runs (that includes
  the test leads, which is what the device sees). The shifted curve is cut
  where it reaches the new cutoff; that point is the expected capacity.

As a cross-check the calculated capacity is compared with Peukert's law,
``Ah(I) = Ah(I₀)·(I₀/I)^(k−1)``, with ``k`` fitted to the MK ES17-12
datasheet's constant-current table (MK Battery, ES17-12 spec sheet, 2018:
amps to each end voltage at 5 min–20 h, 25 °C; fitted over 30–300 min, within
about 3%). Our batteries deliver about a third more than that datasheet, so
it's used only for the *shape* of the rate dependence, never for absolute Ah.
When the two estimates disagree by more than ``AGREEMENT_PCT`` the
description says the estimate is uncertain. (From our 10 A runs both give
about 11.5–11.8 Ah at 15 A; at 20 A they would disagree by more than 1 Ah.)

Voltage sag
-----------
How far a run's voltage sits below the reference over the middle of the
discharge, scaled to the standard current. Both curves are compared at the
same fraction of their *own* capacity (``SAG_WINDOW``), so a battery that
simply holds less isn't counted twice: what's left is mostly current × extra
resistance, which is what browns a robot out. Averaging over the run makes it
steadier than the BD380's one-off resistance reading.
"""

from __future__ import annotations

import sqlite3
import statistics
from dataclasses import dataclass

import numpy as np

from . import db
from .models import DischargeSession

Conditions = tuple[float | None, float | None]  # (current A, cutoff V), rounded to 0.1

STANDARD_CURRENT_A = 15.0
STANDARD_CUTOFF_V = 11.0
STANDARD_TEST: Conditions = (STANDARD_CURRENT_A, STANDARD_CUTOFF_V)
STANDARD_TIMEOUT_S = 7200  # about 50 min expected; generous margin

MIN_FLEET = 3  # batteries with a full test at the same settings for a measured reference
REFERENCE_FLOOR_PCT = 80.0  # runs below this % of the median are left out of the reference
SAG_WINDOW = (0.2, 0.8)  # fraction of each run's own capacity the sag is averaged over

CELLS = 6  # 12 V lead-acid
GRID_POINTS = 201
LOAD_FRACTION = 0.5  # samples below this fraction of the setpoint aren't "under load"
AGREEMENT_PCT = 5.0  # shift model vs Peukert; beyond this the estimate is flagged

# Peukert exponent by end voltage per cell, fitted to the MK ES17-12 table.
_PEUKERT_VPC = (1.60, 1.65, 1.67, 1.70, 1.75, 1.80, 1.85)
_PEUKERT_K = (1.186, 1.196, 1.204, 1.210, 1.232, 1.261, 1.302)


def conditions_of(test: DischargeSession) -> Conditions:
    """Test settings at the device's 0.1 A / 0.1 V resolution."""
    current = round(test.current_A, 1) if test.current_A is not None else None
    cutoff = round(test.cutoff_V, 1) if test.cutoff_V is not None else None
    return current, cutoff


def describe(cond: Conditions) -> str:
    """'10 A to 11.0 V'."""
    current, cutoff = cond
    cur = f"{current:g} A" if current is not None else "? A"
    cut = f"{cutoff:.1f} V" if cutoff is not None else "? V"
    return f"{cur} to {cut}"


def is_standard(current_A: float | None, cutoff_V: float | None) -> bool:
    """Whether these settings are the standard test (at the device's 0.1 resolution)."""
    if current_A is None or cutoff_V is None:
        return False
    return (round(current_A, 1), round(cutoff_V, 1)) == STANDARD_TEST


def peukert_k(cutoff_V: float) -> float:
    """Peukert exponent for a 12 V lead-acid battery discharged to ``cutoff_V``."""
    return float(np.interp(cutoff_V / CELLS, _PEUKERT_VPC, _PEUKERT_K))


def scale_capacity(Ah: float, from_A: float, to_A: float, cutoff_V: float) -> float:
    """Capacity at ``to_A`` given capacity at ``from_A``, both to ``cutoff_V``."""
    return Ah * (from_A / to_A) ** (peukert_k(cutoff_V) - 1)


@dataclass
class ReferenceCurve:
    current_A: float
    cutoff_V: float
    ah: np.ndarray  # delivered Ah, increasing, ending at expected_Ah
    volts: np.ndarray  # terminal voltage under load at each ah
    expected_Ah: float
    kind: str  # "measured" | "calculated"
    n_runs: int
    source: Conditions  # settings the runs were recorded at
    median_mOhm: float | None = None
    peukert_Ah: float | None = None  # cross-check, calculated curves only

    @property
    def conditions(self) -> Conditions:
        return round(self.current_A, 1), round(self.cutoff_V, 1)

    @property
    def uncertain(self) -> bool:
        if self.peukert_Ah is None:
            return False
        return abs(self.expected_Ah / self.peukert_Ah - 1) * 100 > AGREEMENT_PCT

    @property
    def description(self) -> str:
        runs = f"{self.n_runs} run{'s' if self.n_runs != 1 else ''}"
        if self.kind == "measured":
            text = f"median of {runs}"
        else:
            text = f"calculated from {runs} at {describe(self.source)}"
            if self.uncertain:
                text += " (estimate uncertain)"
        return text

    @property
    def title(self) -> str:
        """'Reference 15 A to 11.0 V: ~12.1 Ah (calculated from 13 runs at 10 A to 11.0 V)'."""
        return (f"Reference {describe(self.conditions)}: "
                f"~{self.expected_Ah:.1f} Ah ({self.description})")

    def minutes(self) -> np.ndarray:
        return self.ah / self.current_A * 60

    def seconds(self) -> np.ndarray:
        return self.ah / self.current_A * 3600

    def wh(self) -> np.ndarray:
        """Cumulative energy at each point (trapezoid of V·dAh)."""
        steps = np.diff(self.ah) * (self.volts[1:] + self.volts[:-1]) / 2
        return np.concatenate(([0.0], np.cumsum(steps)))

    def volts_at(self, x: float, xs: np.ndarray) -> float | None:
        """Voltage at ``x`` on the axis ``xs`` (one of ah, minutes(), wh()), or None outside it."""
        if len(xs) == 0 or x < xs[0] or x > xs[-1]:
            return None
        return float(np.interp(x, xs, self.volts))


# --- building curves from recorded runs ---


def _latest_tests(conn: sqlite3.Connection) -> dict[Conditions, list]:
    """Each active battery's latest full test, grouped by test settings."""
    groups: dict[Conditions, list] = {}
    for battery in db.list_batteries(conn):
        latest: dict[Conditions, DischargeSession] = {}
        for test in db.list_full_tests(conn, battery.id):  # oldest first, so the latest wins
            latest[conditions_of(test)] = test
        for cond, test in latest.items():
            if None not in cond:
                groups.setdefault(cond, []).append(test)
    return groups


def _loaded_curve(conn: sqlite3.Connection, test: DischargeSession) -> tuple[np.ndarray, np.ndarray] | None:
    """(Ah, V) of a run while under load, Ah strictly increasing; None if too short."""
    rows = db.get_discharge_data(conn, test.id)
    threshold = (test.current_A or 0) * 1000 * LOAD_FRACTION
    loaded = [r for r in rows if r["current_mA"] > threshold]
    if len(loaded) < 10:
        return None
    capacity = np.maximum.accumulate(np.array([r["capacity_mAh"] for r in loaded], float)) / 1000
    volts = np.array([r["voltage_mV"] for r in loaded], float) / 1000
    ah, first = np.unique(capacity, return_index=True)
    if len(ah) < 10 or ah[-1] <= 0:
        return None
    return ah, volts[first]


def _normalised_run(conn: sqlite3.Connection, test, grid: np.ndarray) -> tuple[np.ndarray, float] | None:
    """(voltage on the capacity-fraction grid, delivered Ah) for one run, or None if unusable."""
    curve = _loaded_curve(conn, test)
    if curve is None:
        return None
    ah, volts = curve
    return np.interp(grid, ah / ah[-1], volts), float(ah[-1])


def _median_curve(conn: sqlite3.Connection, cond: Conditions, tests: list) -> ReferenceCurve | None:
    grid = np.linspace(0.0, 1.0, GRID_POINTS)
    runs = []
    for test in tests:
        run = _normalised_run(conn, test, grid)
        if run is not None:
            runs.append((test, *run))
    if not runs:
        return None
    # The reference is a *healthy* battery: leave out runs far below the rest
    # (a dead battery), so they can't drag it down.
    floor = statistics.median(total for _t, _v, total in runs) * REFERENCE_FLOOR_PCT / 100
    runs = [run for run in runs if run[2] >= floor]
    if len(runs) < MIN_FLEET:
        return None
    curves = [volts for _t, volts, _total in runs]
    expected = statistics.median(total for _t, _v, total in runs)
    resistances = [t.final_mOhm for t, _v, _total in runs if t.final_mOhm]
    current, cutoff = cond
    return ReferenceCurve(
        current_A=current, cutoff_V=cutoff,
        ah=grid * expected, volts=np.median(np.array(curves), axis=0),
        expected_Ah=expected, kind="measured", n_runs=len(curves), source=cond,
        median_mOhm=statistics.median(resistances) if resistances else None,
    )


def measured_curve(conn: sqlite3.Connection, current_A: float, cutoff_V: float) -> ReferenceCurve | None:
    """Median curve of the fleet's latest full tests at these settings, if enough exist."""
    cond = (round(current_A, 1), round(cutoff_V, 1))
    return _median_curve(conn, cond, _latest_tests(conn).get(cond, []))


def shift_curve(source: ReferenceCurve, current_A: float, cutoff_V: float) -> ReferenceCurve | None:
    """Move a measured curve to another current (ΔI·R) and cut it at ``cutoff_V``.

    None when the source has no resistance, starts below the new cutoff, or never
    reaches it (that would mean extrapolating past the recorded data).
    """
    if not source.median_mOhm:
        return None
    shifted = source.volts - (current_A - source.current_A) * source.median_mOhm / 1000
    below = np.nonzero(shifted <= cutoff_V)[0]
    if len(below) == 0 or below[0] == 0:
        return None
    i = below[0]
    # Linear interpolation of the exact crossing between points i-1 and i.
    v0, v1 = shifted[i - 1], shifted[i]
    t = (v0 - cutoff_V) / (v0 - v1) if v0 != v1 else 1.0
    crossing = source.ah[i - 1] + t * (source.ah[i] - source.ah[i - 1])
    ah = np.append(source.ah[:i], crossing)
    volts = np.append(shifted[:i], cutoff_V)

    peukert = None
    if round(source.cutoff_V, 1) == round(cutoff_V, 1):
        peukert = scale_capacity(source.expected_Ah, source.current_A, current_A, cutoff_V)
    return ReferenceCurve(
        current_A=current_A, cutoff_V=cutoff_V, ah=ah, volts=volts,
        expected_Ah=float(crossing), kind="calculated", n_runs=source.n_runs,
        source=source.conditions, median_mOhm=source.median_mOhm, peukert_Ah=peukert,
    )


def calculated_curve(conn: sqlite3.Connection, current_A: float, cutoff_V: float) -> ReferenceCurve | None:
    """Reference for these settings, calculated from the best-covered other settings."""
    target = (round(current_A, 1), round(cutoff_V, 1))
    candidates = []
    for cond, tests in _latest_tests(conn).items():
        if cond == target or len(tests) < MIN_FLEET:
            continue
        source = _median_curve(conn, cond, tests)
        if source is not None:
            # Most runs first; then the closest current, then the same cutoff.
            candidates.append(((-source.n_runs, abs(cond[0] - target[0]), cond[1] != target[1]), source))
    for _key, source in sorted(candidates, key=lambda c: c[0]):
        curve = shift_curve(source, target[0], target[1])
        if curve is not None:
            return curve
    return None


def reference_curve(conn: sqlite3.Connection, current_A: float, cutoff_V: float) -> ReferenceCurve | None:
    """Measured reference if the fleet has enough runs at these settings, else calculated."""
    return measured_curve(conn, current_A, cutoff_V) or calculated_curve(conn, current_A, cutoff_V)


class References:
    """Reference curves for one database, each computed once (they read every sample)."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._curves: dict[Conditions, ReferenceCurve | None] = {}

    def get(self, cond: Conditions) -> ReferenceCurve | None:
        if None in cond:
            return None
        cond = (round(cond[0], 1), round(cond[1], 1))
        if cond not in self._curves:
            self._curves[cond] = reference_curve(self.conn, *cond)
        return self._curves[cond]

    @property
    def standard(self) -> ReferenceCurve | None:
        return self.get(STANDARD_TEST)


def sag_V(conn: sqlite3.Connection, test: DischargeSession, curve: ReferenceCurve) -> float | None:
    """How far ``test`` runs below ``curve`` (+ = lower), scaled to the standard current.

    Compared at the same fraction of each one's own capacity, averaged over
    ``SAG_WINDOW``. None if the run has no samples or no current recorded.
    """
    if not test.current_A:
        return None
    run = _loaded_curve(conn, test)
    if run is None:
        return None
    ah, volts = run
    fraction = np.linspace(*SAG_WINDOW, 61)
    below = (np.interp(fraction * curve.expected_Ah, curve.ah, curve.volts)
             - np.interp(fraction * ah[-1], ah, volts))
    return float(np.mean(below)) * STANDARD_CURRENT_A / test.current_A
