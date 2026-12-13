"""Display formatting shared across GUI widgets."""

from __future__ import annotations

from datetime import datetime, timezone

from bd380.models import DischargeSession
from bd380.session import CUTOFF, END_REASON_LABELS


def local_datetime(iso: str | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    """Format a stored UTC ISO timestamp in local time."""
    if not iso:
        return "?"
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso[:16].replace("T", " ")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime(fmt)


def duration(seconds: float | None) -> str:
    """'3h 17m', '42m', or '35s'."""
    if seconds is None:
        return "-"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    hours, minutes = divmod(seconds // 60, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"


def end_reason(session: DischargeSession) -> str:
    """Human label for why a session ended (or that it's still running)."""
    if session.status == "active":
        return "Recording…"
    if session.end_reason:
        return END_REASON_LABELS.get(session.end_reason, session.end_reason)
    return session.status.capitalize()


def is_full_test(session: DischargeSession) -> bool:
    """A run that went all the way to cutoff, so its capacity is meaningful.

    Sessions recorded before end reasons existed count if they completed.
    """
    if session.status != "completed":
        return False
    return session.end_reason in (None, CUTOFF)


def session_line(session: DischargeSession, *, with_date: bool = True) -> str:
    """One-line summary: '2026-12-09 14:30 | 16.475 Ah | 3h 17m | Cutoff reached'."""
    parts = [local_datetime(session.started_at)] if with_date else []
    if session.delivered_mAh:
        parts.append(f"{session.delivered_mAh / 1000:.3f} Ah")
    if session.duration_s:
        parts.append(duration(session.duration_s))
    parts.append(end_reason(session))
    return " | ".join(parts)


def session_tooltip(session: DischargeSession) -> str:
    """Multi-line details for hover tooltips."""
    lines = [f"Started: {local_datetime(session.started_at)}", f"Result: {end_reason(session)}"]
    if session.current_A or session.cutoff_V:
        lines.append(f"Settings: {session.current_A or '?'} A to {session.cutoff_V or '?'} V")
    if session.delivered_mAh is not None:
        lines.append(f"Delivered: {session.delivered_mAh / 1000:.3f} Ah, "
                     f"{(session.delivered_mWh or 0) / 1000:.2f} Wh")
    if session.final_mOhm:
        lines.append(f"Internal resistance: {session.final_mOhm} mΩ")
    if session.duration_s:
        lines.append(f"Duration: {duration(session.duration_s)}")
    if session.notes:
        lines.append(f"Notes: {session.notes}")
    return "\n".join(lines)


RATING_COLORS = {
    "match": "#27ae60",
    "practice": "#f39c12",
    "retire": "#e74c3c",
    "unrated": "#888888",
    "untested": "#888888",
}


def percent(value: float | None, *, signed: bool = False) -> str:
    if value is None:
        return "–"
    if signed:
        return "±0%" if round(value) == 0 else f"{value:+.0f}%"
    return f"{value:.0f}%"


def sag_text(sag_V: float | None) -> str:
    """'+202 mV' below the reference (+ is worse), or '–'."""
    return "–" if sag_V is None else f"{round(sag_V * 1000):+d} mV"


def _local(iso: str | None) -> datetime | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone()


def _clock(dt: datetime) -> str:
    return f"{dt:%I:%M %p}".lstrip("0").lower()


def when(iso: str | None) -> str:
    """Short, relative-to-today time: '2:15 pm', 'yesterday 6:30 pm', 'Dec 3'."""
    dt = _local(iso)
    if dt is None:
        return "?"
    days = (datetime.now().astimezone().date() - dt.date()).days
    if days == 0:
        return _clock(dt)
    if days == 1:
        return f"yesterday {_clock(dt)}"
    return f"{dt:%b} {dt.day}" if dt.year == datetime.now().year else f"{dt:%Y-%m-%d}"


def beak_text(reading) -> str:
    """'Good · 16 mΩ · 13.52 V · 130% charge', leaving out what wasn't entered."""
    if reading is None:
        return ""
    parts = [reading.status] if reading.status else []
    if reading.resistance_mOhm is not None:
        parts.append(f"{reading.resistance_mOhm:g} mΩ")
    if reading.voltage_V is not None:
        parts.append(f"{reading.voltage_V:.2f} V")
    if reading.soc_pct is not None:
        parts.append(f"{reading.soc_pct:g}% charge")
    return " · ".join(parts) or "(no values)"
