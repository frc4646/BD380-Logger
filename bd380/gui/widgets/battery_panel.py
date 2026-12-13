"""Battery selection panel widget."""

from __future__ import annotations

import sqlite3

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from bd380 import db, health
from bd380.models import Battery

from ..formatting import RATING_COLORS, local_datetime, sag_text
from .beak_dialog import BeakDialog


class BatteryDialog(QDialog):
    """Dialog for adding or editing a battery."""

    def __init__(self, parent=None, battery: Battery | None = None) -> None:
        super().__init__(parent)
        self._battery = battery
        self.setWindowTitle("Edit Battery" if battery else "Add Battery")
        self.setMinimumWidth(300)
        self._setup_ui()
        if battery:
            self._populate(battery)

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.label_edit = QLineEdit()
        self.label_edit.setPlaceholderText("e.g. #1, Blue, Comp-A")
        form.addRow("Label:", self.label_edit)

        self.manufacturer_edit = QLineEdit()
        self.manufacturer_edit.setPlaceholderText("e.g. MK Battery")
        form.addRow("Manufacturer:", self.manufacturer_edit)

        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("e.g. ES17-12")
        form.addRow("Model:", self.model_edit)

        self.nominal_spin = QDoubleSpinBox()
        self.nominal_spin.setRange(0, 100)
        self.nominal_spin.setDecimals(1)
        self.nominal_spin.setSuffix(" Ah")
        self.nominal_spin.setValue(17.0)
        form.addRow("Nominal Capacity:", self.nominal_spin)

        self.year_spin = QSpinBox()
        self.year_spin.setRange(0, 2100)
        self.year_spin.setSpecialValueText("--")  # Show "--" when value is 0
        self.year_spin.setValue(0)
        form.addRow("Year:", self.year_spin)

        self.notes_edit = QLineEdit()
        form.addRow("Notes:", self.notes_edit)

        layout.addLayout(form)

        # Buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _populate(self, battery: Battery) -> None:
        """Fill form with existing battery data."""
        self.label_edit.setText(battery.label)
        self.manufacturer_edit.setText(battery.manufacturer or "")
        self.model_edit.setText(battery.model or "")
        self.nominal_spin.setValue(battery.nominal_Ah or 0)
        self.year_spin.setValue(battery.year or 0)
        self.notes_edit.setText(battery.notes or "")

    def get_battery_data(self) -> dict:
        """Get the entered battery data."""
        return {
            "label": self.label_edit.text().strip(),
            "manufacturer": self.manufacturer_edit.text().strip() or None,
            "model": self.model_edit.text().strip() or None,
            "nominal_Ah": self.nominal_spin.value() or None,
            "year": self.year_spin.value() or None,
            "notes": self.notes_edit.text().strip() or None,
        }


UNASSIGNED = "__unassigned__"


def _dot_icon(color: str) -> QIcon:
    pix = QPixmap(12, 12)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(1, 1, 10, 10)
    p.end()
    return QIcon(pix)


class BatteryPanel(QGroupBox):
    """Battery picker with a health badge per battery.

    The first entry, "Unassigned runs", stands for sessions recorded without a
    battery; selecting it (or nothing) means ``selected_battery`` is None.
    """

    battery_changed = Signal(object)  # Battery or None
    log_changed = Signal(str)  # a Beak reading was recorded (message for the event log)

    def __init__(self, conn: sqlite3.Connection) -> None:
        super().__init__("Battery")
        self._conn = conn
        self._batteries: list[Battery] = []
        self._setup_ui()
        self.refresh()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        self.battery_list = QListWidget()
        self.battery_list.setMinimumHeight(90)
        self.battery_list.setMaximumHeight(150)
        self.battery_list.currentItemChanged.connect(self._on_battery_selected)
        self.battery_list.itemDoubleClicked.connect(lambda _item: self._edit_battery())
        layout.addWidget(self.battery_list)

        btn_row = QHBoxLayout()
        self.add_btn = QPushButton("Add…")
        self.add_btn.setToolTip("Add a battery")
        self.add_btn.clicked.connect(self._add_battery)
        self.edit_btn = QPushButton("Edit…")
        self.edit_btn.setToolTip("Edit the selected battery (or double-click it)")
        self.edit_btn.clicked.connect(self._edit_battery)
        self.edit_btn.setEnabled(False)
        btn_row.addWidget(self.add_btn)
        btn_row.addWidget(self.edit_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        log_row = QHBoxLayout()
        self.beak_btn = QPushButton("Beak…")
        self.beak_btn.setToolTip("Enter a Battery Beak reading for the selected battery")
        self.beak_btn.clicked.connect(self.record_beak)
        self.beak_btn.setEnabled(False)
        log_row.addWidget(self.beak_btn)
        log_row.addStretch()
        layout.addLayout(log_row)

    def refresh(self) -> None:
        """Reload batteries and their health badges, keeping the selection."""
        current_id = self._current_data()
        self.battery_list.blockSignals(True)
        self.battery_list.clear()

        try:
            rows = health.all_battery_health(self._conn)
        except Exception:
            rows = []
        self._batteries = [h.battery for h in rows]

        unassigned = QListWidgetItem("Unassigned runs")
        unassigned.setData(Qt.ItemDataRole.UserRole, UNASSIGNED)
        unassigned.setForeground(QColor(RATING_COLORS["untested"]))
        unassigned.setToolTip("Runs recorded without a battery. Right-click one to assign it.")
        self.battery_list.addItem(unassigned)

        for h in rows:
            bat = h.battery
            rating, reasons = h.assess()
            badge = health.RATING_LABELS[rating]
            if h.pct_of_reference is not None:
                badge = f"{h.pct_of_reference:.0f}% · {badge}"
            elif h.latest_Ah is not None:
                badge = f"{h.latest_Ah:.1f} Ah · {badge}"
            if h.warnings:
                badge += " ⚠"
            item = QListWidgetItem(_dot_icon(RATING_COLORS[rating]), f"{bat.label}    {badge}")
            item.setData(Qt.ItemDataRole.UserRole, bat.id)
            tip = [f"{bat.label}: {health.RATING_LABELS[rating]}"]
            if bat.nominal_Ah:
                tip.append(f"Nominal: {bat.nominal_Ah:g} Ah")
            tip.append(f"Full tests: {len(h.tests)}")
            if h.latest_Ah is not None:
                tip.append(f"Latest: {h.latest_Ah:.2f} Ah ({local_datetime(h.last_tested, '%Y-%m-%d')})")
            if h.sag_V is not None:
                tip.append(f"Voltage vs reference: {sag_text(h.sag_V)} below")
            tip += [f"• {r}" for r in reasons]
            item.setToolTip("\n".join(tip))
            self.battery_list.addItem(item)

        # Restore the selection quietly; only announce it if it actually changed.
        self._select_data(current_id or UNASSIGNED)
        self.battery_list.blockSignals(False)
        if self._current_data() != current_id:
            self._on_battery_selected(self.battery_list.currentItem(), None)
        else:
            self._update_title()

    def _current_data(self) -> str | None:
        item = self.battery_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _select_data(self, data: str) -> None:
        for i in range(self.battery_list.count()):
            item = self.battery_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == data:
                self.battery_list.setCurrentItem(item)
                return
        self.battery_list.setCurrentRow(0)

    def select_battery(self, battery_id: str | None) -> None:
        self._select_data(battery_id or UNASSIGNED)

    def _update_title(self) -> None:
        battery = self.selected_battery
        self.edit_btn.setEnabled(battery is not None)
        self.beak_btn.setEnabled(battery is not None)
        self.setTitle(f"Battery: {battery.label}" if battery else "Battery")

    def _on_battery_selected(self, current: QListWidgetItem | None, previous) -> None:
        self._update_title()
        self.battery_changed.emit(self.selected_battery)

    def _add_battery(self) -> None:
        dialog = BatteryDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data = dialog.get_battery_data()
        if not data["label"]:
            QMessageBox.warning(self, "Add Battery", "A label is required.")
            return
        if db.get_battery_by_label(self._conn, data["label"]):
            QMessageBox.warning(self, "Add Battery", f"Battery '{data['label']}' already exists.")
            return
        try:
            battery_id = db.create_battery(self._conn, **data)
            self._conn.commit()
        except Exception as e:
            QMessageBox.warning(self, "Add Battery", f"Failed to add battery: {e}")
            return
        self.refresh()
        self.select_battery(battery_id)

    def _edit_battery(self) -> None:
        battery = self.selected_battery
        if not battery:
            return
        dialog = BatteryDialog(self, battery=battery)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data = dialog.get_battery_data()
        if not data["label"]:
            QMessageBox.warning(self, "Edit Battery", "A label is required.")
            return
        if data["label"] != battery.label and db.get_battery_by_label(self._conn, data["label"]):
            QMessageBox.warning(self, "Edit Battery", f"Battery '{data['label']}' already exists.")
            return
        try:
            db.update_battery(self._conn, battery.id, **data)
            self._conn.commit()
        except Exception as e:
            QMessageBox.warning(self, "Edit Battery", f"Failed to update battery: {e}")
            return
        self.refresh()
        self.battery_changed.emit(self.selected_battery)

    # --- Beak readings ---

    def record_beak(self) -> None:
        battery = self.selected_battery
        if not battery:
            return
        dialog = BeakDialog(battery.label, db.beak_statuses(self._conn), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.is_empty():
            return
        try:
            db.add_beak_reading(self._conn, battery.id, **dialog.values())
            self._conn.commit()
        except Exception as e:
            QMessageBox.warning(self, "Beak reading", f"Failed to save the reading: {e}")
            return
        self.refresh()
        self.log_changed.emit(f"Beak reading saved for {battery.label}")

    @property
    def batteries(self) -> list[Battery]:
        return list(self._batteries)

    @property
    def selected_battery_id(self) -> str | None:
        data = self._current_data()
        return None if data in (None, UNASSIGNED) else data

    @property
    def selected_battery(self) -> Battery | None:
        battery_id = self.selected_battery_id
        return next((b for b in self._batteries if b.id == battery_id), None)
