"""Battery selection panel widget."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from bd380 import db
from bd380.models import Battery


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
        self.notes_edit.setText(battery.notes or "")

    def get_battery_data(self) -> dict:
        """Get the entered battery data."""
        return {
            "label": self.label_edit.text().strip(),
            "manufacturer": self.manufacturer_edit.text().strip() or None,
            "model": self.model_edit.text().strip() or None,
            "nominal_Ah": self.nominal_spin.value() or None,
            "notes": self.notes_edit.text().strip() or None,
        }


class BatteryPanel(QGroupBox):
    """Panel for selecting a battery to associate with recording."""

    battery_changed = Signal(object)  # Emits Battery or None

    def __init__(self) -> None:
        super().__init__("Battery")
        self._batteries: list[Battery] = []
        self._setup_ui()
        self._load_batteries()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # Battery selection row
        select_row = QHBoxLayout()
        self.battery_combo = QComboBox()
        self.battery_combo.setMinimumWidth(150)
        self.battery_combo.currentIndexChanged.connect(self._on_battery_selected)

        self.add_btn = QPushButton("+")
        self.add_btn.setFixedWidth(30)
        self.add_btn.setToolTip("Add new battery")
        self.add_btn.clicked.connect(self._add_battery)

        self.edit_btn = QPushButton("✎")
        self.edit_btn.setFixedWidth(30)
        self.edit_btn.setToolTip("Edit selected battery")
        self.edit_btn.clicked.connect(self._edit_battery)
        self.edit_btn.setEnabled(False)

        self.refresh_btn = QPushButton("↻")
        self.refresh_btn.setFixedWidth(30)
        self.refresh_btn.setToolTip("Refresh battery list")
        self.refresh_btn.clicked.connect(self._load_batteries)

        select_row.addWidget(self.battery_combo, stretch=1)
        select_row.addWidget(self.add_btn)
        select_row.addWidget(self.edit_btn)
        select_row.addWidget(self.refresh_btn)

        layout.addLayout(select_row)

    def _load_batteries(self) -> None:
        """Load batteries from database into dropdown."""
        current_id = self.selected_battery_id
        self.battery_combo.clear()
        self.battery_combo.addItem("(No battery)", None)

        try:
            with db.connect() as conn:
                self._batteries = db.list_batteries(conn)
        except Exception:
            self._batteries = []

        for bat in self._batteries:
            display = bat.label
            if bat.nominal_Ah:
                display += f" ({bat.nominal_Ah:.0f}Ah)"
            self.battery_combo.addItem(display, bat.id)

        # Restore previous selection if possible
        if current_id:
            for i in range(self.battery_combo.count()):
                if self.battery_combo.itemData(i) == current_id:
                    self.battery_combo.setCurrentIndex(i)
                    break

    def _on_battery_selected(self, index: int) -> None:
        """Handle battery selection change."""
        battery = self.selected_battery
        self.edit_btn.setEnabled(battery is not None)
        self.battery_changed.emit(battery)

    def _add_battery(self) -> None:
        """Show dialog to add a new battery."""
        dialog = BatteryDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = dialog.get_battery_data()
            if not data["label"]:
                QMessageBox.warning(self, "Error", "Battery label is required.")
                return

            try:
                with db.connect() as conn:
                    # Check for duplicate
                    existing = db.get_battery_by_label(conn, data["label"])
                    if existing:
                        QMessageBox.warning(
                            self, "Error", f"Battery '{data['label']}' already exists."
                        )
                        return

                    battery_id = db.create_battery(conn, **data)
                    conn.commit()

                # Reload and select the new battery
                self._load_batteries()
                for i in range(self.battery_combo.count()):
                    if self.battery_combo.itemData(i) == battery_id:
                        self.battery_combo.setCurrentIndex(i)
                        break

            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to add battery: {e}")

    def _edit_battery(self) -> None:
        """Show dialog to edit the selected battery."""
        battery = self.selected_battery
        if not battery:
            return

        dialog = BatteryDialog(self, battery=battery)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = dialog.get_battery_data()
            if not data["label"]:
                QMessageBox.warning(self, "Error", "Battery label is required.")
                return

            try:
                with db.connect() as conn:
                    # Check for duplicate label (excluding current battery)
                    if data["label"] != battery.label:
                        existing = db.get_battery_by_label(conn, data["label"])
                        if existing:
                            QMessageBox.warning(
                                self, "Error", f"Battery '{data['label']}' already exists."
                            )
                            return

                    db.update_battery(conn, battery.id, **data)
                    conn.commit()

                # Reload to reflect changes
                self._load_batteries()

            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to update battery: {e}")

    @property
    def selected_battery_id(self) -> str | None:
        """Get the ID of the currently selected battery."""
        idx = self.battery_combo.currentIndex()
        if idx >= 0:
            return self.battery_combo.itemData(idx)
        return None

    @property
    def selected_battery(self) -> Battery | None:
        """Get the currently selected battery."""
        battery_id = self.selected_battery_id
        if battery_id:
            for bat in self._batteries:
                if bat.id == battery_id:
                    return bat
        return None
