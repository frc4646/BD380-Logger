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
    """Writes samples to ``<out>.jsonl`` and ``<out>.csv`` in parallel."""

    def __init__(self, out: Path):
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
        return self

    def __exit__(self, *exc: tuple[type[BaseException], BaseException, TracebackType]) -> None:
        for f in (self._jsonl, self._csv):
            if f is not None:
                f.flush()
                f.close()

    async def __aenter__(self) -> "Recorder":
        return self.__enter__()

    async def __aexit__(self, *exc: tuple[type[BaseException], BaseException, TracebackType]) -> None:
        self.__exit__(*exc)

    def write(self, sample: Sample) -> None:
        if self._jsonl is None or self._writer is None:
            raise RuntimeError("Recorder not open")
        d = asdict(sample)
        self._jsonl.write(json.dumps({"type": "sample", **d}) + "\n")
        self._writer.writerow({k: d.get(k) for k in CSV_FIELDS})
