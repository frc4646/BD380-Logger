"""Form for entering a Battery Beak reading."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QDateTime
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QComboBox,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)


def _when_edit() -> QDateTimeEdit:
    edit = QDateTimeEdit(QDateTime.currentDateTime())
    edit.setCalendarPopup(True)
    edit.setDisplayFormat("yyyy-MM-dd  h:mm ap")
    edit.setMaximumDateTime(QDateTime.currentDateTime().addSecs(60))
    return edit


def _local(edit: QDateTimeEdit) -> datetime:
    """The edit's value as a naive local datetime (db stores it as UTC)."""
    return edit.dateTime().toPython().replace(microsecond=0)


def _buttons(dialog: QDialog) -> QDialogButtonBox:
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


class BeakDialog(QDialog):
    """Enter a Battery Beak reading. Every field is optional."""

    def __init__(self, battery_label: str, statuses: list[str] | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Beak reading: {battery_label}")
        self.setMinimumWidth(320)
        layout = QVBoxLayout(self)
        hint = QLabel("Copy what the Beak shows; leave the rest blank.")
        hint.setStyleSheet("color: #888;")
        layout.addWidget(hint)

        form = QFormLayout()
        self.when_edit = _when_edit()
        form.addRow("Taken at:", self.when_edit)
        self.status_edit = QComboBox()
        self.status_edit.setEditable(True)
        self.status_edit.addItems([""] + sorted(set(statuses or []) | {"Good"}))
        self.status_edit.lineEdit().setPlaceholderText("e.g. Good")
        form.addRow("Status:", self.status_edit)
        self.fields: dict[str, QLineEdit] = {}
        for key, label, lo, hi, placeholder in (
            ("soc_pct", "Charge (%):", 0, 200, "e.g. 130"),
            ("voltage_V", "V0 (V, at 0 A):", 0, 20, "e.g. 13.516"),
            ("rint_ohm", "Rint (Ω):", 0, 1, "e.g. 0.016"),
        ):
            edit = QLineEdit()
            validator = QDoubleValidator(lo, hi, 3, edit)
            validator.setNotation(QDoubleValidator.Notation.StandardNotation)
            edit.setValidator(validator)
            edit.setPlaceholderText(placeholder)
            self.fields[key] = edit
            form.addRow(label, edit)
        self.notes_edit = QLineEdit()
        form.addRow("Notes:", self.notes_edit)
        layout.addLayout(form)
        layout.addWidget(_buttons(self))

    def values(self) -> dict:
        out: dict = {"taken_at": _local(self.when_edit),
                     "notes": self.notes_edit.text().strip() or None}
        for key, edit in self.fields.items():
            text = edit.text().strip().replace(",", ".")
            try:
                out[key] = float(text) if text else None
            except ValueError:
                out[key] = None
        rint = out.pop("rint_ohm")  # the Beak shows ohms; stored as mΩ
        out["resistance_mOhm"] = None if rint is None else round(rint * 1000, 3)
        out["status"] = self.status_edit.currentText().strip() or None
        return out

    def is_empty(self) -> bool:
        v = self.values()
        return all(v[k] is None for k in ("soc_pct", "voltage_V", "resistance_mOhm", "status")) \
            and not v["notes"]
