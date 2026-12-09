"""A model 12 V lead-acid battery for tests: V = OCV(state of charge) − I·R."""

from __future__ import annotations

from bd380 import db


def ocv(fraction: float) -> float:
    """A lead-acid-like open-circuit curve over the usable capacity."""
    return 12.9 - 1.2 * fraction - 1.0 * fraction**6


def discharge(capacity_Ah: float, current_A: float, r_mOhm: float, cutoff_V: float):
    """Sample rows of a model battery discharged at ``current_A`` until ``cutoff_V``."""
    rows, q, step = [], 0.0, 0.02
    while True:
        v = ocv(q / capacity_Ah) - current_A * r_mOhm / 1000
        rows.append((q / current_A * 3600, round(v * 1000), round(current_A * 1000),
                     round(q * 1000), round(q * v * 1000), 25, round(r_mOhm)))
        if v <= cutoff_V or q >= capacity_Ah:
            return rows
        q += step


def delivered_Ah(capacity_Ah: float, current_A: float = 10.0, r_mOhm: float = 60.0,
                 cutoff_V: float = 11.0) -> float:
    """What a model battery delivers on a test."""
    return discharge(capacity_Ah, current_A, r_mOhm, cutoff_V)[-1][3] / 1000


def record(conn, battery_id, day, *, capacity_Ah=16.0, current_A=10.0, cutoff_V=11.0,
           r_mOhm=60.0, reported_mOhm=None, status="completed", end_reason="cutoff"):
    """Record one model run with its samples; returns the session id."""
    rows = discharge(capacity_Ah, current_A, r_mOhm, cutoff_V)
    sid = db.create_discharge_session(
        conn, battery_id=battery_id, current_A=current_A, cutoff_V=cutoff_V,
        started_at=f"2026-01-{day:02d}T10:00:00Z",
    )
    db.insert_discharge_data_batch(conn, sid, rows)
    db.complete_discharge_session(
        conn, sid, delivered_mAh=rows[-1][3], delivered_mWh=rows[-1][4],
        final_mOhm=round(reported_mOhm if reported_mOhm is not None else r_mOhm),
        duration_s=int(rows[-1][0]), status=status, end_reason=end_reason,
    )
    return sid


def batteries(conn, n=3, *, prefix="B"):
    """``n`` new 18 Ah batteries labelled B0, B1, …; returns their ids."""
    return [db.create_battery(conn, label=f"{prefix}{i}", nominal_Ah=18) for i in range(n)]
