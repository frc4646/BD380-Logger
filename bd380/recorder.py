"""Raw sample log: one JSONL record per polled sample, including the raw frame.

This is a debugging / reverse-engineering aid (``bd380 log --raw``). The
SQLite database is the source of truth for recorded sessions.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import IO

from .protocol import Sample


class RawLog:
    """Appends every sample (discharging or not) to a JSONL file."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f: IO[str] | None = self.path.open("a", encoding="utf-8")
        self._f.write(json.dumps({
            "type": "header",
            "started_at": datetime.now(timezone.utc).isoformat(),
        }) + "\n")

    def write(self, sample: Sample, *, wall_time: str | None = None) -> None:
        if self._f is None:
            raise RuntimeError("RawLog is closed")
        self._f.write(json.dumps({"type": "sample", "wall_time": wall_time, **asdict(sample)}) + "\n")

    def flush(self) -> None:
        if self._f is not None:
            self._f.flush()

    def close(self) -> None:
        if self._f is not None:
            self._f.close()
            self._f = None

    def __enter__(self) -> "RawLog":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
