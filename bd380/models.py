"""Data models for battery tracking."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Optional


@dataclass
class Battery:
    """Represents a physical battery in the system."""

    id: str
    label: str
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    nominal_Ah: Optional[float] = None
    year: Optional[int] = None
    purchased_on: Optional[str] = None
    retired_on: Optional[str] = None
    notes: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Battery:
        """Construct from a database row."""
        return cls(**dict(row))

    @property
    def is_retired(self) -> bool:
        """Check if battery is retired."""
        return self.retired_on is not None


@dataclass
class DischargeSession:
    """Represents a BD380 discharge test session."""

    id: str
    battery_id: Optional[str] = None
    device_address: Optional[str] = None
    started_at: str = ""
    ended_at: Optional[str] = None
    status: str = "active"
    cutoff_V: Optional[float] = None
    current_A: Optional[float] = None
    delivered_mAh: Optional[int] = None
    delivered_mWh: Optional[int] = None
    final_mOhm: Optional[int] = None
    final_voltage_mV: Optional[int] = None
    duration_s: Optional[int] = None
    sample_count: Optional[int] = None
    log_path: Optional[str] = None
    notes: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""
    timeout_s: Optional[int] = None
    end_reason: Optional[str] = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> DischargeSession:
        """Construct from a database row."""
        return cls(**dict(row))


@dataclass
class BeakReading:
    """A Battery Beak check. Every reading is optional.

    ``voltage_V`` is the Beak's V0 (no load), ``resistance_mOhm`` its Rint (shown in
    ohms on the Beak), ``soc_pct`` its "Charge" (over 100% straight off the charger)
    and ``status`` its verdict word, e.g. "Good".
    """

    id: str
    battery_id: str
    taken_at: str
    voltage_V: Optional[float] = None
    resistance_mOhm: Optional[float] = None
    soc_pct: Optional[float] = None
    status: Optional[str] = None
    notes: Optional[str] = None
    created_at: str = ""

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> BeakReading:
        return cls(**dict(row))
