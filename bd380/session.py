"""Discharge session tracking shared by the CLI and GUI.

``SessionRecorder`` watches the stream of samples from a BD380 and turns it
into ``discharge_session`` + ``discharge_data`` rows:

- A session starts when the device enters the discharging state. If the
  device is mid-discharge and a matching unfinished session exists (app
  restart, long link drop), that session is resumed instead.
- Every discharging sample is written to the DB; commits are batched on a
  short timer so a crash loses at most ``commit_interval_s`` of data.
- A session ends when the device leaves the discharging state; the end
  reason (cutoff / timeout / user stop / device stop) is inferred from the
  last sample and whether the host asked for a stop.
- ``abort()`` ends a session from the host side (user disconnect, app exit).
  A dropped link does *not* end the session — call ``on_link_lost()`` and
  keep feeding samples after reconnecting.

No Qt or asyncio here, so it's straightforward to test.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from . import db
from .models import DischargeSession
from .protocol import Sample, State
from .recorder import RawLog

DEFAULT_TIMEOUT_S = 14400  # 4 h — the longest run we support

# End reasons
CUTOFF = "cutoff"
TIMEOUT = "timeout"
USER_STOP = "user_stop"
DEVICE_STOP = "device_stop"  # stopped from the front panel or for an unknown reason
DISCONNECTED = "disconnected"
APP_CLOSED = "app_closed"
INTERRUPTED = "interrupted"

END_REASON_LABELS = {
    CUTOFF: "Cutoff reached",
    TIMEOUT: "Timed out",
    USER_STOP: "Stopped by user",
    DEVICE_STOP: "Stopped on device",
    DISCONNECTED: "Disconnected",
    APP_CLOSED: "App closed",
    INTERRUPTED: "Interrupted",
}

# Last discharging sample within this margin of the cutoff voltage counts as "cutoff reached".
CUTOFF_MARGIN_mV = 200
# Elapsed time within this margin of the timeout counts as "timed out".
TIMEOUT_MARGIN_S = 90
# If the last discharging sample is more than this far (device time) from the end,
# we didn't see the end happen (link drop, slow polling) and can't judge by voltage.
CONTINUITY_S = 10
# A discharge that starts this soon after we asked for one is the one we asked for.
START_REQUEST_WINDOW_S = 30


@dataclass
class SessionStarted:
    session_id: str
    resumed: bool = False


@dataclass
class SessionEnded:
    session: DischargeSession


SessionEvent = SessionStarted | SessionEnded


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


class SessionRecorder:
    """Turns a sample stream into recorded discharge sessions."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        device_address: str | None = None,
        battery_id: str | None = None,
        timeout_s: int = DEFAULT_TIMEOUT_S,
        raw_log: RawLog | None = None,
        commit_interval_s: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.conn = conn
        # These are read when a session starts; changing them mid-session has no effect.
        self.device_address = device_address
        self.battery_id = battery_id
        self.timeout_s = timeout_s
        self.raw_log = raw_log

        self._commit_interval_s = commit_interval_s
        self._clock = clock
        self._wall_clock = wall_clock
        self._last_commit = clock()

        self.session_id: str | None = None
        self._session_timeout_s = timeout_s
        self._session_cutoff_V: float | None = None
        self._last_sample: Sample | None = None
        self._stop_requested = False
        self._start_requested_at: datetime | None = None

    @property
    def active(self) -> bool:
        return self.session_id is not None

    @property
    def last_sample(self) -> Sample | None:
        return self._last_sample

    # --- inputs ---

    def on_sample(self, sample: Sample) -> SessionEvent | None:
        """Feed one polled sample. Returns an event if a session started or ended."""
        now = self._wall_clock()
        if self.raw_log is not None:
            self.raw_log.write(sample, wall_time=_iso(now))

        discharging = sample.state == State.DISCHARGING
        event: SessionEvent | None = None

        if discharging and self.session_id is None:
            event = self._start(sample, now)
        elif not discharging and self.session_id is not None:
            event = self._end(
                status="completed",
                end_reason=self._infer_end_reason(sample),
                final_sample=sample,
            )

        if discharging and self.session_id is not None:
            self._record(sample, now)
            self._maybe_commit()
        return event

    def request_start(self) -> None:
        """Note that the host just told the device to start (for the session start time)."""
        self._start_requested_at = self._wall_clock()

    def request_stop(self) -> None:
        """Note that the host asked the device to stop (for the end reason)."""
        self._stop_requested = True

    def on_link_lost(self) -> None:
        """The BLE link dropped. Keep the session open; just make sure data is saved."""
        self.commit()

    def abort(self, end_reason: str) -> SessionEnded | None:
        """End the active session from the host side (disconnect, app exit)."""
        if self.session_id is None:
            return None
        return self._end(status="aborted", end_reason=end_reason)

    def commit(self) -> None:
        self.conn.commit()
        self._last_commit = self._clock()
        if self.raw_log is not None:
            self.raw_log.flush()

    def close(self, abort_reason: str | None = APP_CLOSED) -> SessionEnded | None:
        """Finish up. Aborts any active session with ``abort_reason`` (None to leave it open)."""
        event = self.abort(abort_reason) if abort_reason else None
        self.commit()
        if self.raw_log is not None:
            self.raw_log.close()
        return event

    # --- internals ---

    def _start(self, sample: Sample, now: datetime) -> SessionStarted:
        self._stop_requested = False
        self._last_sample = None
        resumable = db.find_resumable_session(
            self.conn, self.device_address, sample.elapsed_s, now=now
        )
        if resumable is not None:
            db.reopen_session(self.conn, resumable.id)
            self.session_id = resumable.id
            self._session_timeout_s = resumable.timeout_s or self.timeout_s
            self._session_cutoff_V = resumable.cutoff_V
            self.commit()
            return SessionStarted(resumable.id, resumed=True)

        # Prefer the settings the device reports over what the host asked for:
        # the discharge may have been started from the front panel.
        cutoff_V = sample.cutoff_V or None
        current_A = sample.setpoint_A or None
        requested = self._start_requested_at
        self._start_requested_at = None
        if requested is not None and (now - requested).total_seconds() <= START_REQUEST_WINDOW_S:
            started_at = _iso(requested)
        else:
            # We joined a discharge already in progress: back-date to when the device began.
            started_at = _iso(datetime.fromtimestamp(now.timestamp() - sample.elapsed_s, timezone.utc))
        self.session_id = db.create_discharge_session(
            self.conn,
            battery_id=self.battery_id,
            device_address=self.device_address,
            cutoff_V=cutoff_V,
            current_A=current_A,
            timeout_s=self.timeout_s,
            log_path=str(self.raw_log.path) if self.raw_log else None,
            started_at=started_at,
        )
        self._session_timeout_s = self.timeout_s
        self._session_cutoff_V = cutoff_V
        self.commit()
        return SessionStarted(self.session_id)

    def _record(self, sample: Sample, now: datetime) -> None:
        self._last_sample = sample
        db.insert_discharge_data(
            self.conn,
            self.session_id,
            elapsed_s=sample.elapsed_s,
            voltage_mV=sample.voltage_mV,
            current_mA=sample.current_mA,
            capacity_mAh=sample.capacity_mAh,
            energy_mWh=sample.energy_mWh,
            temp_C=sample.temp_C,
            resistance_mOhm=sample.resistance_mOhm,
            wall_time=_iso(now),
            state=sample.state,
            temp_ext_C=sample.temp_ext_C,
        )

    def _maybe_commit(self) -> None:
        if self._clock() - self._last_commit >= self._commit_interval_s:
            self.commit()

    def _infer_end_reason(self, end_sample: Sample) -> str:
        """Why the device left the discharging state.

        ``end_sample`` is the first non-discharging sample; the device holds its
        timer there, so its elapsed time is when the discharge actually ended.
        """
        if self._stop_requested:
            return USER_STOP
        last = self._last_sample
        if last is None:
            return DEVICE_STOP
        end_elapsed = max(last.elapsed_s, end_sample.elapsed_s)
        if self._session_timeout_s and end_elapsed >= self._session_timeout_s - TIMEOUT_MARGIN_S:
            return TIMEOUT
        cutoff_V = last.cutoff_V or self._session_cutoff_V
        if cutoff_V and last.voltage_mV <= cutoff_V * 1000 + CUTOFF_MARGIN_mV:
            return CUTOFF
        if end_sample.elapsed_s - last.elapsed_s > CONTINUITY_S:
            # We missed the end; reaching cutoff is by far the likeliest reason.
            return CUTOFF
        return DEVICE_STOP

    def _end(
        self, *, status: str, end_reason: str, final_sample: Sample | None = None
    ) -> SessionEnded:
        session_id = self.session_id
        self.commit()
        db.finalize_from_data(self.conn, session_id, status=status, end_reason=end_reason)
        last = self._last_sample
        if (
            final_sample is not None
            and last is not None
            and final_sample.elapsed_s >= last.elapsed_s
            and final_sample.capacity_mAh >= last.capacity_mAh
        ):
            # The device holds its totals after stopping; they include anything
            # delivered after the last discharging sample we saw.
            self.conn.execute(
                """
                UPDATE discharge_session
                SET delivered_mAh = ?, delivered_mWh = ?, duration_s = ?
                WHERE id = ?
                """,
                (final_sample.capacity_mAh, max(final_sample.energy_mWh, last.energy_mWh),
                 final_sample.elapsed_s, session_id),
            )
        # finalize_from_data stamps ended_at from the last sample; prefer "now" for live ends.
        self.conn.execute(
            "UPDATE discharge_session SET ended_at = ? WHERE id = ?",
            (_iso(self._wall_clock()), session_id),
        )
        self.commit()
        self.session_id = None
        self._stop_requested = False
        session = db.get_discharge_session(self.conn, session_id)
        return SessionEnded(session)
