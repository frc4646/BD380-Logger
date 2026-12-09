"""Discharge session comparison dialog."""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
import pyqtgraph as pg

from bd380 import db, health, reference
from bd380.models import Battery, DischargeSession

from .. import plot_theme
from ..config import get_setting, set_setting
from ..formatting import session_line
from .history_panel import style_session_item


# Axis field configuration: key -> (label, unit, scale factor)
# Scale converts raw DB value to display value
AXIS_FIELDS = [
    ("elapsed_s", "Time", "s", 1),
    ("voltage_mV", "Voltage", "V", 0.001),
    ("current_mA", "Current", "A", 0.001),
    ("capacity_mAh", "Capacity", "Ah", 0.001),
    ("energy_mWh", "Energy", "Wh", 0.001),
    ("temp_C", "Temperature", "°C", 1),
    ("resistance_mOhm", "Resistance", "mΩ", 1),
]

# Colors for different curves (30 distinct colors)
CURVE_COLORS = [
    "#e74c3c",  # Red
    "#3498db",  # Blue
    "#2ecc71",  # Green
    "#f39c12",  # Orange
    "#9b59b6",  # Purple
    "#1abc9c",  # Teal
    "#e91e63",  # Pink
    "#795548",  # Brown
    "#00bcd4",  # Cyan
    "#cddc39",  # Lime
    "#ff5722",  # Deep Orange
    "#607d8b",  # Blue Grey
    "#8bc34a",  # Light Green
    "#ffc107",  # Amber
    "#673ab7",  # Deep Purple
    "#03a9f4",  # Light Blue
    "#ff9800",  # Orange
    "#4caf50",  # Green
    "#f44336",  # Red
    "#2196f3",  # Blue
    "#ffeb3b",  # Yellow
    "#9c27b0",  # Purple
    "#00e676",  # Green Accent
    "#ff4081",  # Pink Accent
    "#18ffff",  # Cyan Accent
    "#76ff03",  # Light Green Accent
    "#ffab40",  # Orange Accent
    "#536dfe",  # Indigo Accent
    "#b388ff",  # Purple Accent
    "#64ffda",  # Teal Accent
]

MAX_SELECTIONS = 30
MAX_REFERENCES = 3  # one reference per distinct test setting among the checked runs

# X fields the reference curve can be drawn against (only with voltage on Y).
REFERENCE_X = {
    "elapsed_s": lambda curve: curve.seconds(),
    "capacity_mAh": lambda curve: curve.ah,
    "energy_mWh": lambda curve: curve.wh(),
}


class BatterySelectDialog(QDialog):
    """Simple dialog to select a battery from a list."""

    def __init__(self, parent, batteries: dict[str, Battery]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Select Battery")
        self.setMinimumWidth(300)
        self._batteries = batteries
        self._selected_id: str | None = None
        self._selected_name: str | None = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel("Select a battery:"))

        self.battery_list = QListWidget()
        self.battery_list.itemDoubleClicked.connect(self._on_double_click)

        # Add "Unassigned" option first
        unassigned = QListWidgetItem("(Unassigned)")
        unassigned.setData(Qt.ItemDataRole.UserRole, None)
        self.battery_list.addItem(unassigned)

        # Add batteries sorted by label
        for battery in sorted(self._batteries.values(), key=lambda b: b.label.lower()):
            display = battery.label
            if battery.nominal_Ah:
                display += f" ({battery.nominal_Ah:.0f}Ah)"
            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, battery.id)
            self.battery_list.addItem(item)

        layout.addWidget(self.battery_list)

        # Buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_double_click(self, item: QListWidgetItem) -> None:
        """Accept on double-click."""
        self.accept()

    def accept(self) -> None:
        """Store selection before accepting."""
        item = self.battery_list.currentItem()
        if item:
            self._selected_id = item.data(Qt.ItemDataRole.UserRole)
            self._selected_name = item.text()
        super().accept()

    @property
    def selected_battery_id(self) -> str | None:
        return self._selected_id

    @property
    def selected_battery_name(self) -> str | None:
        return self._selected_name


class ComparisonDialog(QDialog):
    """Dialog for comparing discharge sessions on a plot."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Compare Discharge Sessions")
        self.setMinimumSize(1000, 700)
        self.showMaximized()
        self._sessions: list[DischargeSession] = []
        self._batteries: dict[str, Battery] = {}
        self._curves: list[pg.PlotDataItem] = []
        self._curve_data: list[tuple[list, list, str]] = []  # (x_values, y_values, name)
        self._setup_ui()
        self._load_sessions()

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)

        # Left side: session selection
        left_panel = QWidget()
        self.left_panel = left_panel
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)

        left_layout.addWidget(QLabel("Select sessions to compare:"))

        self.session_list = QListWidget()
        self.session_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.session_list.itemChanged.connect(self._on_selection_changed)
        left_layout.addWidget(self.session_list)

        # Buttons row 1: selection
        btn_layout = QHBoxLayout()
        self.select_all_btn = QPushButton("Select All")
        self.select_all_btn.clicked.connect(self._select_all)
        self.clear_btn = QPushButton("Clear All")
        self.clear_btn.clicked.connect(self._clear_all)
        btn_layout.addWidget(self.select_all_btn)
        btn_layout.addWidget(self.clear_btn)
        left_layout.addLayout(btn_layout)

        # Buttons row 2: edit / delete
        btn_layout2 = QHBoxLayout()
        self.change_battery_btn = QPushButton("Change Battery")
        self.change_battery_btn.clicked.connect(self._change_battery)
        self.change_battery_btn.setToolTip("Change the battery assignment for checked sessions")
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.clicked.connect(self._delete_selected)
        btn_layout2.addWidget(self.change_battery_btn)
        btn_layout2.addWidget(self.delete_btn)
        left_layout.addLayout(btn_layout2)

        # Right side: axis selectors + plot
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)

        # Axis selector row
        axis_row = QHBoxLayout()
        axis_row.addWidget(QLabel("X Axis:"))
        self.x_axis_combo = QComboBox()
        for key, label, unit, _ in AXIS_FIELDS:
            self.x_axis_combo.addItem(f"{label} ({unit})", key)
        self.x_axis_combo.setCurrentIndex(3)  # Default: Time
        self.x_axis_combo.currentIndexChanged.connect(self._update_plots)
        axis_row.addWidget(self.x_axis_combo)

        axis_row.addSpacing(20)

        axis_row.addWidget(QLabel("Y Axis:"))
        self.y_axis_combo = QComboBox()
        for key, label, unit, _ in AXIS_FIELDS:
            self.y_axis_combo.addItem(f"{label} ({unit})", key)
        self.y_axis_combo.setCurrentIndex(1)  # Default: Voltage
        self.y_axis_combo.currentIndexChanged.connect(self._update_plots)
        axis_row.addWidget(self.y_axis_combo)

        axis_row.addSpacing(20)
        self.reference_check = QCheckBox("Show reference")
        self.reference_check.setChecked(bool(get_setting("show_reference", True)))
        self.reference_check.setToolTip(
            "What a typical healthy battery does at each checked run's test settings "
            "(voltage against time, capacity or energy)"
        )
        self.reference_check.toggled.connect(self._on_reference_toggled)
        axis_row.addWidget(self.reference_check)
        axis_row.addStretch()
        self.full_screen_btn = QPushButton("Full Screen")
        self.full_screen_btn.setToolTip("Show only the graph, full screen (⌃⌘F)")
        self.full_screen_btn.setShortcut(QKeySequence(QKeySequence.StandardKey.FullScreen))
        self.full_screen_btn.clicked.connect(self._toggle_full_screen)
        axis_row.addWidget(self.full_screen_btn)
        self._restore_state = None  # window state to return to; None when not full screen

        right_layout.addLayout(axis_row)

        # Plot widget - single configurable plot
        self.graphics_widget = pg.GraphicsLayoutWidget()
        plot_theme.register(self.graphics_widget)
        self.plot = self.graphics_widget.addPlot()
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.plot.addLegend()

        # Crosshair for hover values
        self.vline = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen("#888", width=1, style=Qt.PenStyle.DashLine))
        self.hline = pg.InfiniteLine(angle=0, movable=False, pen=pg.mkPen("#888", width=1, style=Qt.PenStyle.DashLine))
        self.plot.addItem(self.vline, ignoreBounds=True)
        self.plot.addItem(self.hline, ignoreBounds=True)
        self.vline.setVisible(False)
        self.hline.setVisible(False)

        # Value label (tooltip)
        self.value_label = pg.TextItem(anchor=(0, 1), fill=pg.mkBrush(0, 0, 0, 180))
        self.value_label.setFont(pg.QtGui.QFont("Menlo", 9))
        self.plot.addItem(self.value_label, ignoreBounds=True)
        self.value_label.setVisible(False)

        # A dot on each curve where it crosses the cursor
        self.markers = pg.ScatterPlotItem(size=9, pen=pg.mkPen("w", width=1.5))
        self.markers.setZValue(20)
        self.plot.addItem(self.markers, ignoreBounds=True)

        # Connect mouse events
        self.plot.scene().sigMouseMoved.connect(self._on_mouse_moved)
        self.graphics_widget.leaveEvent = self._on_mouse_leave

        right_layout.addWidget(self.graphics_widget)

        # Use splitter for resizable panels
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setSizes([150, 850])

        layout.addWidget(splitter)

    def _load_sessions(self) -> None:
        """Load sessions from database."""
        try:
            with db.connect() as conn:
                # Get all sessions with data
                self._sessions = db.list_all_sessions(conn, limit=100)

                # Get batteries for display names
                batteries = db.list_batteries(conn, include_retired=True)
                self._batteries = {b.id: b for b in batteries}

        except Exception:
            self._sessions = []
            self._batteries = {}

        # Group sessions by battery
        grouped: dict[str, list[DischargeSession]] = {}
        for session in self._sessions:
            battery_id = session.battery_id or "unknown"
            if battery_id not in grouped:
                grouped[battery_id] = []
            grouped[battery_id].append(session)

        # Sort batteries by name
        def battery_sort_key(battery_id: str) -> str:
            if battery_id == "unknown":
                return "zzz"  # Put unknown at end
            battery = self._batteries.get(battery_id)
            return battery.label.lower() if battery else "zzz"

        sorted_battery_ids = sorted(grouped.keys(), key=battery_sort_key)

        # Populate list with headers
        self.session_list.clear()
        for battery_id in sorted_battery_ids:
            sessions = grouped[battery_id]

            # Add battery header
            battery_name = "Unknown Battery"
            if battery_id != "unknown" and battery_id in self._batteries:
                battery = self._batteries[battery_id]
                battery_name = battery.label
                if battery.manufacturer:
                    battery_name += f" [{battery.manufacturer}]"
                if battery.model:
                    battery_name += f" ({battery.model})"
                if battery.nominal_Ah:
                    battery_name += f" {battery.nominal_Ah:.0f}Ah"

            header = QListWidgetItem(f"{battery_name}")
            header.setFlags(Qt.ItemFlag.NoItemFlags)  # Not selectable or checkable
            header.setBackground(Qt.GlobalColor.darkGray)
            header.setForeground(Qt.GlobalColor.white)
            self.session_list.addItem(header)

            # Add sessions under this battery
            for session in sessions:
                display = f"  {session_line(session)}"

                item = QListWidgetItem(display)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                item.setData(Qt.ItemDataRole.UserRole, session.id)
                style_session_item(item, session)
                self.session_list.addItem(item)

    def _on_selection_changed(self, item: QListWidgetItem) -> None:
        """Handle session selection change."""
        self._update_plots()

    def _select_all(self) -> None:
        """Select all sessions (up to MAX_SELECTIONS)."""
        count = 0
        for i in range(self.session_list.count()):
            item = self.session_list.item(i)
            # Skip header items (not checkable)
            if not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                continue
            if count < MAX_SELECTIONS:
                item.setCheckState(Qt.CheckState.Checked)
                count += 1
            else:
                item.setCheckState(Qt.CheckState.Unchecked)
        self._update_plots()

    def _clear_all(self) -> None:
        """Clear all selections."""
        for i in range(self.session_list.count()):
            item = self.session_list.item(i)
            # Skip header items (not checkable)
            if not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                continue
            item.setCheckState(Qt.CheckState.Unchecked)
        self._update_plots()

    def _delete_selected(self) -> None:
        """Delete all checked sessions after confirmation."""
        selected_ids = self._get_selected_session_ids()
        if not selected_ids:
            QMessageBox.information(self, "No Selection", "Check one or more sessions to delete.")
            return

        count = len(selected_ids)
        msg = f"Delete {count} session{'s' if count > 1 else ''}?\n\nThis will permanently remove the session data."
        reply = QMessageBox.question(
            self,
            "Confirm Delete",
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply != QMessageBox.StandardButton.Yes:
            return

        try:
            with db.connect() as conn:
                for session_id in selected_ids:
                    db.delete_discharge_session(conn, session_id)
                conn.commit()
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Failed to delete sessions: {e}")
            return

        # Reload the list
        self._load_sessions()
        self._update_plots()

    def _change_battery(self) -> None:
        """Change the battery assignment for checked sessions."""
        selected_ids = self._get_selected_session_ids()
        if not selected_ids:
            QMessageBox.information(self, "No Selection", "Check one or more sessions to change.")
            return

        # Show dialog to select battery
        dialog = BatterySelectDialog(self, self._batteries)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        new_battery_id = dialog.selected_battery_id
        new_battery_name = dialog.selected_battery_name or "Unassigned"

        count = len(selected_ids)
        msg = f"Change {count} session{'s' if count > 1 else ''} to battery '{new_battery_name}'?"
        reply = QMessageBox.question(
            self,
            "Confirm Change",
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )

        if reply != QMessageBox.StandardButton.Yes:
            return

        try:
            with db.connect() as conn:
                for session_id in selected_ids:
                    db.update_session_battery(conn, session_id, new_battery_id)
                conn.commit()
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Failed to update sessions: {e}")
            return

        # Reload the list
        self._load_sessions()
        self._update_plots()

    def _get_selected_session_ids(self) -> list[str]:
        """Get IDs of selected sessions."""
        selected = []
        for i in range(self.session_list.count()):
            item = self.session_list.item(i)
            # Skip header items (not checkable)
            if not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                continue
            if item.checkState() == Qt.CheckState.Checked:
                session_id = item.data(Qt.ItemDataRole.UserRole)
                selected.append(session_id)
        return selected[:MAX_SELECTIONS]

    def _get_axis_config(self, key: str) -> tuple[str, str, float]:
        """Get label, unit, scale for an axis field key."""
        for k, label, unit, scale in AXIS_FIELDS:
            if k == key:
                return label, unit, scale
        return key, "", 1

    def _on_mouse_moved(self, pos) -> None:
        """Handle mouse movement for crosshair and tooltip."""
        if not self._curve_data:
            return

        # Map position to plot coordinates
        if self.plot.sceneBoundingRect().contains(pos):
            mouse_point = self.plot.vb.mapSceneToView(pos)
            x = mouse_point.x()
            y = mouse_point.y()

            # Show crosshair
            self.vline.setPos(x)
            self.hline.setPos(y)
            self.vline.setVisible(True)
            self.hline.setVisible(True)

            # Find nearest point on each curve and build tooltip
            x_label, x_unit, _ = self._get_axis_config(self.x_axis_combo.currentData())
            y_label, y_unit, _ = self._get_axis_config(self.y_axis_combo.currentData())

            lines = [f"<b>{x_label}: {x:.2f} {x_unit}</b>"]
            spots = []
            for x_vals, y_vals, name, color in self._curve_data:
                if not x_vals:
                    continue
                # Skip if x is outside this curve's data range
                x_min, x_max = min(x_vals), max(x_vals)
                if x < x_min or x > x_max:
                    continue
                # Find nearest x value
                x_arr = np.array(x_vals)
                idx = np.abs(x_arr - x).argmin()
                y_at_x = y_vals[idx]
                spots.append({"pos": (x_vals[idx], y_at_x), "brush": pg.mkBrush(color)})
                lines.append(f"<span style='color:{color}'>{name}: {y_at_x:.2f} {y_unit}</span>")

            plot_theme.style_readout(self.value_label)
            self.value_label.setHtml("<br>".join(lines))
            self.markers.setData(spots)
            self.markers.setVisible(bool(spots))

            plot_theme.place_readout(self.value_label, self.plot, x, y)
            self.value_label.setVisible(True)
        else:
            self._hide_crosshair()

    def _on_mouse_leave(self, event) -> None:
        """Hide crosshair when mouse leaves."""
        self._hide_crosshair()

    def _hide_crosshair(self) -> None:
        """Hide crosshair and tooltip."""
        self.vline.setVisible(False)
        self.hline.setVisible(False)
        self.value_label.setVisible(False)
        self.markers.setVisible(False)

    def _toggle_full_screen(self) -> None:
        if self._restore_state is None:
            self._restore_state = self.windowState()
            self.left_panel.hide()
            self.showFullScreen()
            self.full_screen_btn.setText("Exit Full Screen")
            self.full_screen_btn.setToolTip("Back to the normal layout (Esc)")
        else:
            self.left_panel.show()
            self.setWindowState(self._restore_state)
            self._restore_state = None
            self.full_screen_btn.setText("Full Screen")
            self.full_screen_btn.setToolTip("Show only the graph, full screen (⌃⌘F)")
        # setText() resets a button's shortcut to its mnemonic, so set it again.
        self.full_screen_btn.setShortcut(QKeySequence(QKeySequence.StandardKey.FullScreen))

    def keyPressEvent(self, event) -> None:
        # In full screen, Esc leaves full screen instead of closing the dialog.
        if event.key() == Qt.Key.Key_Escape and self._restore_state is not None:
            self._toggle_full_screen()
            return
        super().keyPressEvent(event)

    def _on_reference_toggled(self, checked: bool) -> None:
        set_setting("show_reference", checked)
        self._update_plots()

    def _plot_references(self, conn, sessions: list[DischargeSession], x_key: str) -> None:
        """Draw the reference curve for each distinct test setting among ``sessions``."""
        conditions: list[health.Conditions] = []
        for session in sessions:
            cond = health.conditions_of(session)
            if None not in cond and cond not in conditions:
                conditions.append(cond)
        color = QColor(plot_theme.colors()[1])
        color.setAlpha(150)
        for cond in conditions[:MAX_REFERENCES]:
            curve = reference.reference_curve(conn, *cond)
            if curve is None:
                continue
            xs = REFERENCE_X[x_key](curve)
            item = self.plot.plot(
                xs, curve.volts,
                pen=pg.mkPen(color=color, width=3, style=Qt.PenStyle.DashDotLine),
                name=curve.title,
            )
            item.setZValue(-10)
            short = f"Reference {health.describe(curve.conditions)}"
            self._curve_data.append((list(xs), list(curve.volts), short, color.name()))

    def _update_plots(self) -> None:
        """Update plot with selected sessions and axes."""
        # Clear existing curves and data
        self.plot.clear()
        self._curve_data = []

        # Re-add crosshair items after clear
        self.plot.addItem(self.vline, ignoreBounds=True)
        self.plot.addItem(self.hline, ignoreBounds=True)
        self.plot.addItem(self.value_label, ignoreBounds=True)
        self.plot.addItem(self.markers, ignoreBounds=True)

        # Re-add legend
        if self.plot.legend:
            self.plot.legend.clear()

        # Get selected axis fields
        x_key = self.x_axis_combo.currentData()
        y_key = self.y_axis_combo.currentData()

        x_label, x_unit, x_scale = self._get_axis_config(x_key)
        y_label, y_unit, y_scale = self._get_axis_config(y_key)

        # Update axis labels
        self.plot.setLabel("bottom", x_label, units=x_unit)
        self.plot.setLabel("left", y_label, units=y_unit)

        reference_applies = y_key == "voltage_mV" and x_key in REFERENCE_X
        self.reference_check.setEnabled(reference_applies)
        plotted: list[DischargeSession] = []

        selected_ids = self._get_selected_session_ids()
        if not selected_ids:
            return

        try:
            with db.connect() as conn:
                for i, session_id in enumerate(selected_ids):
                    # Get session info for legend
                    session = db.get_discharge_session(conn, session_id)
                    if not session:
                        continue

                    # Get discharge data
                    data = db.get_discharge_data(conn, session_id)
                    if not data:
                        continue

                    # Extract arrays with scaling
                    x_values = [d[x_key] * x_scale for d in data]
                    y_values = [d[y_key] * y_scale for d in data]

                    # Build legend name
                    battery_name = "Unknown"
                    if session.battery_id and session.battery_id in self._batteries:
                        battery_name = self._batteries[session.battery_id].label
                    # Convert UTC to local time for legend
                    date_str = ""
                    if session.started_at:
                        try:
                            utc_dt = datetime.fromisoformat(session.started_at.replace("Z", "+00:00"))
                            if utc_dt.tzinfo is None:
                                utc_dt = utc_dt.replace(tzinfo=timezone.utc)
                            local_dt = utc_dt.astimezone()
                            date_str = local_dt.strftime("%Y-%m-%d")
                        except ValueError:
                            date_str = session.started_at[:10]
                    legend_name = f"{battery_name} ({date_str})"

                    color = CURVE_COLORS[i % len(CURVE_COLORS)]
                    pen = pg.mkPen(color=color, width=2)

                    self.plot.plot(
                        x_values, y_values,
                        pen=pen,
                        name=legend_name
                    )

                    # Store data for tooltip lookup
                    self._curve_data.append((x_values, y_values, legend_name, color))
                    plotted.append(session)

                if reference_applies and self.reference_check.isChecked():
                    self._plot_references(conn, plotted, x_key)

        except Exception:
            pass  # Silently fail, plots just won't update
