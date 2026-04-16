"""Session recorder: one JSONL record per sample, plus a sidecar CSV."""

from __future__ import annotations

import csv
import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType

from .protocol import Sample

CSV_FIELDS = [
    "t",
    "state",
    "voltage_mV",
    "current_mA",
    "capacity_mAh",
    "energy_mWh",
    "temp_C",
    "resistance_mOhm",
    "elapsed_s",
    "setpoint_A",
    "cutoff_V",
]


class Recorder:
    """Writes samples to ``<out>.jsonl`` and ``<out>.csv`` in parallel.

    Optionally tracks the session in the SQLite database.
    """

    def __init__(
        self,
        out: Path,
        *,
        battery_id: str | None = None,
        device_address: str | None = None,
        cutoff_V: float | None = None,
        current_A: float | None = None,
        db_path: Path | str | None | bool = None,
    ):
        """Initialize the recorder.

        Args:
            out: Output path for JSONL/CSV files.
            battery_id: Optional battery ULID to associate with this session.
            device_address: BLE address of the BD380.
            cutoff_V: Discharge cutoff voltage setting.
            current_A: Discharge current setting.
            db_path: Database path. None uses default, False disables DB.
        """
        out = Path(out)
        if out.suffix in (".jsonl", ".json"):
            self.jsonl_path = out
            self.csv_path = out.with_suffix(".csv")
        else:
            self.jsonl_path = out.with_suffix(out.suffix + ".jsonl") if out.suffix else out.with_suffix(".jsonl")
            self.csv_path = self.jsonl_path.with_suffix(".csv")
        self._jsonl = None
        self._csv = None
        self._writer: csv.DictWriter | None = None

        # Database integration
        self._battery_id = battery_id
        self._device_address = device_address
        self._cutoff_V = cutoff_V
        self._current_A = current_A
        self._db_path = db_path
        self._session_id: str | None = None
        self._sample_count = 0
        self._last_sample: Sample | None = None
        self._db_enabled = db_path is not False

    def __enter__(self) -> "Recorder":
        self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        self._jsonl = self.jsonl_path.open("w", encoding="utf-8")
        self._csv = self.csv_path.open("w", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._csv, fieldnames=CSV_FIELDS)
        self._writer.writeheader()
        # JSONL header record so consumers know session start wall-time.
        self._jsonl.write(json.dumps({
            "type": "header",
            "started_at": datetime.now(timezone.utc).isoformat(),
        }) + "\n")
        self._jsonl.flush()

        # Create discharge_session row in database
        if self._db_enabled:
            self._start_db_session()

        return self

    def _start_db_session(self) -> None:
        """Insert the discharge_session row on session start."""
        from . import db

        db_path = self._db_path if self._db_path is not None else None
        with db.connect(db_path) as conn:
            self._session_id = db.create_discharge_session(
                conn,
                battery_id=self._battery_id,
                device_address=self._device_address,
                cutoff_V=self._cutoff_V,
                current_A=self._current_A,
                log_path=str(self.jsonl_path),
            )
            conn.commit()

    def __exit__(self, exc_type: type[BaseException] | None, exc_val: BaseException | None, exc_tb: TracebackType | None) -> None:
        for f in (self._jsonl, self._csv):
            if f is not None:
                f.flush()
                f.close()

        # Update discharge_session with final values
        if self._db_enabled and self._session_id:
            self._complete_db_session(aborted=exc_type is not None)

    def _complete_db_session(self, *, aborted: bool = False) -> None:
        """Update the discharge_session row with final values."""
        from . import db

        db_path = self._db_path if self._db_path is not None else None
        with db.connect(db_path) as conn:
            # Extract final values from last sample
            final_mAh = None
            final_mWh = None
            final_mOhm = None
            final_voltage_mV = None
            duration_s = None

            if self._last_sample is not None:
                final_mAh = self._last_sample.capacity_mAh
                final_mWh = self._last_sample.energy_mWh
                final_mOhm = self._last_sample.resistance_mOhm
                final_voltage_mV = self._last_sample.voltage_mV
                duration_s = self._last_sample.elapsed_s

            db.complete_discharge_session(
                conn,
                self._session_id,
                delivered_mAh=final_mAh,
                delivered_mWh=final_mWh,
                final_mOhm=final_mOhm,
                final_voltage_mV=final_voltage_mV,
                duration_s=duration_s,
                sample_count=self._sample_count,
                status="aborted" if aborted else "completed",
            )
            conn.commit()

    async def __aenter__(self) -> "Recorder":
        return self.__enter__()

    async def __aexit__(self, exc_type: type[BaseException] | None, exc_val: BaseException | None, exc_tb: TracebackType | None) -> None:
        self.__exit__(exc_type, exc_val, exc_tb)

    def write(self, sample: Sample) -> None:
        if self._jsonl is None or self._writer is None:
            raise RuntimeError("Recorder not open")
        d = asdict(sample)
        self._jsonl.write(json.dumps({"type": "sample", **d}) + "\n")
        self._writer.writerow({k: d.get(k) for k in CSV_FIELDS})

        # Track for final values
        self._sample_count += 1
        self._last_sample = sample

    @property
    def session_id(self) -> str | None:
        """Return the database session ID, if any."""
        return self._session_id
