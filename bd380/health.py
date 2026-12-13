"""Battery health: is each battery fit for matches, practice, or retirement?

Only full tests count (runs that reached cutoff): a stopped or timed-out run
says nothing about how much a battery can deliver.

Each battery is rated on its latest full test, compared with the **reference
curve** for that test's settings (see ``reference.py``): what a typical
healthy battery in our fleet delivers on the same test. Comparing like with
like means a battery tested at 10 A before the switch to the 15 A standard
test is still rated, and its result is also shown as the equivalent on the
standard test.

* **Capacity** — delivered Ah as a percentage of the reference.
  Match at ``MATCH_PCT`` or more, practice down to ``RETIRE_PCT``, retire below.
* **Voltage sag** — how far the run's voltage sits below the reference under
  load, scaled to the standard current. More than ``SAG_LIMIT_V`` and the
  battery is practice-only however much it delivers: that sag is what browns
  a robot out in a match.
* **Warnings** don't change the rating but say to look closer: internal
  resistance well up since the first test, a big drop since the previous
  test at the same settings (often a charging or temperature problem — retest),
  or a latest test that started below ``FULL_START_V`` at rest, i.e. the
  battery probably wasn't fully charged. Charging isn't logged; a run's
  resting start voltage stands in for it.

Thresholds are module constants so they're easy to tune. On our fleet's
April 2026 tests (10 A), healthy batteries were 100–110% of the reference with
sag between −131 and +2 mV; the two weakest were 91–94% with sag of +128 and
+141 mV, and also had the highest internal resistance (78 and 98 mΩ).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from functools import cached_property

from . import db, reference
from .models import Battery, DischargeSession
from .reference import (  # noqa: F401  (re-exported: the GUI and CLI use them via health)
    MIN_FLEET,
    Conditions,
    ReferenceCurve,
    References,
    conditions_of,
    describe,
)

MATCH = "match"
PRACTICE = "practice"
RETIRE = "retire"
UNRATED = "unrated"  # tested, but there's no reference for any of its tests' settings
UNTESTED = "untested"

# In order from best to worst (the GUI sorts by this order).
RATING_LABELS = {
    MATCH: "Match", PRACTICE: "Practice", RETIRE: "Retire",
    UNRATED: "Not rated", UNTESTED: "Untested",
}

MATCH_PCT = 85.0  # capacity at or above this % of the reference → match
RETIRE_PCT = 70.0  # below this → retire; in between → practice
SAG_LIMIT_V = 0.10  # voltage more than this below the reference (at 15 A) → practice only
R_RISE_WARN_PCT = 50.0  # internal resistance up this much since the first test → warning
DROP_WARN_PCT = 10.0  # capacity down this much since the previous comparable test → warning
# (run-to-run scatter is about ±5%, so smaller drops are noise)
FULL_START_V = 12.8  # resting voltage below this at the start of a run → may not have been full
# (straight off the charger our batteries start at 13.15–13.39 V, surface charge included;
# a fully charged 12 V SLA rests at about 12.8 V or more)


def rating_for_pct(pct: float) -> str:
    """The capacity part of the rating."""
    if pct >= MATCH_PCT:
        return MATCH
    if pct >= RETIRE_PCT:
        return PRACTICE
    return RETIRE


def verdict(pct: float, sag_V: float | None) -> str:
    """Rating for one test: capacity first, then practice-only if the voltage sags."""
    rating = rating_for_pct(pct)
    if rating == MATCH and sag_V is not None and sag_V > SAG_LIMIT_V:
        return PRACTICE
    return rating


@dataclass
class BatteryHealth:
    battery: Battery
    tests: list[DischargeSession] = field(default_factory=list)  # full tests, oldest first
    refs: References | None = None
    start_V: dict[str, float] = field(default_factory=dict)  # session id → resting start voltage

    @property
    def latest(self) -> DischargeSession | None:
        return self.tests[-1] if self.tests else None

    @property
    def latest_Ah(self) -> float | None:
        return self.latest.delivered_mAh / 1000 if self.latest else None

    # --- against the reference ---

    def reference_for(self, test: DischargeSession) -> ReferenceCurve | None:
        return self.refs.get(conditions_of(test)) if self.refs else None

    def pct_for(self, test: DischargeSession) -> float | None:
        """A test's capacity as a percentage of the reference for its settings."""
        ref = self.reference_for(test)
        if ref is None or not test.delivered_mAh:
            return None
        return test.delivered_mAh / 1000 / ref.expected_Ah * 100

    @cached_property
    def rated_test(self) -> DischargeSession | None:
        """Latest full test whose settings have a reference."""
        return next((t for t in reversed(self.tests) if self.reference_for(t)), None)

    @property
    def reference(self) -> ReferenceCurve | None:
        test = self.rated_test
        return self.reference_for(test) if test is not None else None

    @property
    def pct_of_reference(self) -> float | None:
        test = self.rated_test
        return self.pct_for(test) if test is not None else None

    @property
    def rated_on_standard(self) -> bool:
        test = self.rated_test
        return test is not None and reference.is_standard(test.current_A, test.cutoff_V)

    @property
    def standard_Ah(self) -> float | None:
        """What the battery would deliver on the standard test, from its rated test."""
        pct, standard = self.pct_of_reference, self.refs.standard if self.refs else None
        if pct is None or standard is None:
            return None
        return pct / 100 * standard.expected_Ah

    @cached_property
    def sag_V(self) -> float | None:
        """Voltage below the reference under load, at the standard current (+ is worse)."""
        test, ref = self.rated_test, self.reference
        if test is None or ref is None or self.refs is None:
            return None
        return reference.sag_V(self.refs.conn, test, ref)

    # --- trends ---

    @property
    def previous_comparable(self) -> DischargeSession | None:
        """The full test before the latest one at the same settings."""
        latest = self.latest
        if latest is None:
            return None
        cond = conditions_of(latest)
        return next((t for t in reversed(self.tests[:-1]) if conditions_of(t) == cond), None)

    @property
    def change_pct(self) -> float | None:
        """Capacity change since the previous comparable test (+ is better)."""
        latest, previous = self.latest, self.previous_comparable
        if latest is None or previous is None or not previous.delivered_mAh:
            return None
        return (latest.delivered_mAh - previous.delivered_mAh) / previous.delivered_mAh * 100

    @property
    def latest_mOhm(self) -> int | None:
        return self.latest.final_mOhm if self.latest else None

    @property
    def baseline_mOhm(self) -> int | None:
        """Internal resistance at the first full test that recorded one."""
        return next((t.final_mOhm for t in self.tests if t.final_mOhm), None)

    @property
    def r_change_pct(self) -> float | None:
        """Internal resistance change since the first test (+ is worse)."""
        base, latest = self.baseline_mOhm, self.latest_mOhm
        if not base or not latest or len(self.tests) < 2:
            return None
        return (latest - base) / base * 100

    def started_full(self, test: DischargeSession) -> bool | None:
        """Did the run start from a full charge? None when there's no resting reading."""
        v = self.start_V.get(test.id)
        return None if v is None else v >= FULL_START_V

    @property
    def last_tested(self) -> str | None:
        return self.latest.started_at if self.latest else None

    @property
    def warnings(self) -> list[str]:
        """Things worth a closer look that don't change the rating."""
        out = []
        r_rise = self.r_change_pct
        if r_rise is not None and r_rise >= R_RISE_WARN_PCT:
            out.append(f"Internal resistance up {r_rise:.0f}% since the first test")
        change = self.change_pct
        if change is not None and -change >= DROP_WARN_PCT:
            out.append(f"Capacity down {-change:.0f}% since the previous test — "
                       "check it was fully charged and retest")
        latest = self.latest
        if latest is not None and self.started_full(latest) is False:
            out.append(f"Latest test started at {self.start_V[latest.id]:.2f} V at rest "
                       f"(full is {FULL_START_V:.1f} V or more), so it probably wasn't fully "
                       "charged — charge it and retest")
        return out

    def assess(self) -> tuple[str, list[str]]:
        """(rating, reasons): why it got that rating, then any warnings."""
        if not self.tests:
            return UNTESTED, ["No full discharge test yet"]
        pct, ref, test = self.pct_of_reference, self.reference, self.rated_test
        if pct is None:
            return UNRATED, [
                f"No reference for {describe(conditions_of(self.latest))} yet: it needs full "
                f"tests from {MIN_FLEET} batteries at those settings, or at other settings it "
                "can be calculated from"
            ] + self.warnings

        reasons = [
            f"Capacity {pct:.0f}% of the reference: {test.delivered_mAh / 1000:.2f} of "
            f"{ref.expected_Ah:.2f} Ah at {describe(ref.conditions)} ({ref.description})"
        ]
        if not self.rated_on_standard and self.standard_Ah is not None:
            reasons.append(f"About {self.standard_Ah:.1f} Ah on the standard test "
                           f"({describe(reference.STANDARD_TEST)})")
        if test is not self.latest:
            reasons.append("Latest test has no reference; rated on an earlier one")

        sag = self.sag_V
        if sag is not None and sag > SAG_LIMIT_V:
            reasons.append(f"Voltage sags {sag * 1000:.0f} mV below the reference under load "
                           f"(at {reference.STANDARD_CURRENT_A:g} A; limit "
                           f"{SAG_LIMIT_V * 1000:.0f} mV), so practice only")
        return verdict(pct, sag), reasons + self.warnings

    @property
    def rating(self) -> str:
        return self.assess()[0]


def all_battery_health(
    conn: sqlite3.Connection, *, include_retired: bool = False,
    refs: References | None = None,
) -> list[BatteryHealth]:
    """Health of every battery, rated against the reference curves."""
    refs = refs or References(conn)
    tests = [(b, db.list_full_tests(conn, b.id))
             for b in db.list_batteries(conn, include_retired=include_retired)]
    start_V = db.start_voltages(conn, [t.id for _, ts in tests for t in ts])
    return [BatteryHealth(b, ts, refs, start_V) for b, ts in tests]


def battery_health(
    conn: sqlite3.Connection, battery: Battery, refs: References | None = None
) -> BatteryHealth:
    """Health of one battery, rated against the reference curves."""
    tests = db.list_full_tests(conn, battery.id)
    start_V = db.start_voltages(conn, [t.id for t in tests])
    return BatteryHealth(battery, tests, refs or References(conn), start_V)
