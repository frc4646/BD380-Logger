"""End-of-run summary: results, comparison with the previous full test, and notes."""

from __future__ import annotations

import sqlite3

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
)

from bd380 import db, health, reference
from bd380.models import Battery, DischargeSession

from ..formatting import RATING_COLORS, duration, end_reason, is_full_test, local_datetime, sag_text

GOOD = "#27ae60"
BAD = "#e74c3c"
NEUTRAL = "#888888"


def _delta(value: float, unit: str, *, decimals: int, higher_is_better: bool) -> str:
    """Signed, colored change, e.g. '<span style=…>−0.42 Ah</span>'."""
    if abs(value) < 10 ** -decimals / 2:
        return f"<span style='color:{NEUTRAL}'>no change</span>"
    better = (value > 0) == higher_is_better
    sign = "+" if value > 0 else "−"
    color = GOOD if better else BAD
    return f"<span style='color:{color}'>{sign}{abs(value):.{decimals}f} {unit}</span>"


class SessionSummaryDialog(QDialog):
    """Non-modal dialog shown when a discharge finishes."""

    notes_saved = Signal(str)  # session id

    def __init__(
        self,
        conn: sqlite3.Connection,
        session: DischargeSession,
        battery: Battery | None,
        previous: DischargeSession | None,
        parent=None,
        *,
        finished: bool = True,
    ) -> None:
        super().__init__(parent)
        self._conn = conn
        self._session = session
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        name = battery.label if battery else "Unassigned battery"
        heading = "Discharge finished" if finished else f"Run {local_datetime(session.started_at)}"
        self.setWindowTitle(f"{heading} — {name}")
        self.setMinimumWidth(420)
        self._setup_ui(session, battery, previous)

    def _setup_ui(
        self, s: DischargeSession, battery: Battery | None, previous: DischargeSession | None
    ) -> None:
        layout = QVBoxLayout(self)

        full = is_full_test(s)
        headline = QLabel(end_reason(s))
        headline.setStyleSheet(
            f"font-size: 18px; font-weight: bold; color: {GOOD if full else NEUTRAL};"
        )
        layout.addWidget(headline)
        if not full:
            note = QLabel("This run didn't reach cutoff, so it isn't a full capacity test.")
            note.setStyleSheet(f"color: {NEUTRAL};")
            note.setWordWrap(True)
            layout.addWidget(note)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        layout.addLayout(form)

        def row(label: str, text: str) -> None:
            value = QLabel(text)
            value.setTextFormat(Qt.TextFormat.RichText)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(f"{label}:", value)

        row("Battery", battery.label if battery else "—")

        ah = (s.delivered_mAh or 0) / 1000
        capacity = f"<b>{ah:.3f} Ah</b>"
        ref = reference.reference_curve(self._conn, s.current_A, s.cutoff_V) if (
            full and s.current_A and s.cutoff_V and s.delivered_mAh) else None
        pct = sag = None
        if ref is not None:
            pct = ah / ref.expected_Ah * 100
            color = RATING_COLORS[health.rating_for_pct(pct)]
            capacity += f" <span style='color:{color}'>({pct:.0f}% of the reference)</span>"
        row("Delivered", capacity)
        if ref is not None:
            sag = reference.sag_V(self._conn, s, ref)
            if sag is not None:
                color = BAD if sag > health.SAG_LIMIT_V else GOOD
                row("Voltage vs reference",
                    f"<span style='color:{color}'>{sag_text(sag)} below</span> "
                    f"(at {reference.STANDARD_CURRENT_A:g} A; limit "
                    f"{health.SAG_LIMIT_V * 1000:.0f} mV)")
            rating = health.verdict(pct, sag)
            row("This run rates", f"<b style='color:{RATING_COLORS[rating]}'>"
                f"{health.RATING_LABELS[rating]}</b> <span style='color:#888'>"
                f"(vs {ref.description})</span>")
        row("Energy", f"{(s.delivered_mWh or 0) / 1000:.2f} Wh")
        row("Duration", duration(s.duration_s))
        if s.final_mOhm:
            row("Internal resistance", f"{s.final_mOhm} mΩ")
        if s.final_voltage_mV:
            row("Final voltage", f"{s.final_voltage_mV / 1000:.2f} V")
        if s.current_A or s.cutoff_V:
            row("Settings", f"{s.current_A or '?'} A to {s.cutoff_V or '?'} V")

        if previous is not None and full:
            prev_ah = (previous.delivered_mAh or 0) / 1000
            parts = [_delta(ah - prev_ah, "Ah", decimals=2, higher_is_better=True)]
            if s.final_mOhm and previous.final_mOhm:
                parts.append(
                    _delta(s.final_mOhm - previous.final_mOhm, "mΩ", decimals=0, higher_is_better=False)
                )
            row(f"vs {local_datetime(previous.started_at, '%Y-%m-%d')}", ", ".join(parts))

        layout.addWidget(QLabel("Notes:"))
        self.notes_edit = QPlainTextEdit(s.notes or "")
        self.notes_edit.setPlaceholderText("Room temperature, charger used, anything unusual…")
        self.notes_edit.setFixedHeight(80)
        layout.addWidget(self.notes_edit)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

    def _save(self) -> None:
        db.update_session_notes(self._conn, self._session.id, self.notes_edit.toPlainText().strip())
        self._conn.commit()
        self.notes_saved.emit(self._session.id)
        self.close()
