"""Real-time plot widget using pyqtgraph."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget
import pyqtgraph as pg

if TYPE_CHECKING:
    from ..models.overlay_data import OverlaySession
    from ..models.sample_buffer import SampleBuffer


# Plot configuration: key -> (title, y_label, unit, color, buffer_attr)
PLOT_CONFIGS = [
    ("voltage", "Voltage", "Voltage", "V", "#2ecc71", "voltages"),
    ("current", "Current", "Current", "A", "#e74c3c", "currents"),
    ("capacity", "Capacity", "Capacity", "Ah", "#3498db", "capacities"),
    ("energy", "Energy", "Energy", "Wh", "#f39c12", "energies"),
    ("power", "Power", "Power", "W", "#9b59b6", "powers"),
]

# Preset view modes
VIEW_MODES = [
    ("V + Capacity", ["voltage", "capacity"]),
    ("V + I", ["voltage", "current"]),
    ("V + I + P", ["voltage", "current", "power"]),
    ("Capacity + Energy", ["capacity", "energy"]),
    ("All", ["voltage", "current", "capacity", "energy", "power"]),
]

# Overlay colors (muted versions for background display)
OVERLAY_COLORS = [
    "#e74c3c",  # Red
    "#3498db",  # Blue
    "#f39c12",  # Orange
    "#9b59b6",  # Purple
]


class PlotWidget(QWidget):
    """Real-time plot with selectable graph types."""

    def __init__(self) -> None:
        super().__init__()
        self._plots: dict[str, pg.PlotItem] = {}
        self._curves: dict[str, pg.PlotDataItem] = {}
        self._active_plots: list[str] = ["voltage", "capacity"]
        # Overlay support: session_id -> {plot_key -> PlotDataItem}
        self._overlay_curves: dict[str, dict[str, pg.PlotDataItem]] = {}
        self._overlay_data: list[OverlaySession] = []
        # Crosshair support
        self._crosshair_lines: dict[str, pg.InfiniteLine] = {}
        self._value_label: pg.TextItem | None = None
        self._current_buffer: SampleBuffer | None = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # View mode selector row
        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("View:"))
        self.view_combo = QComboBox()
        for label, _ in VIEW_MODES:
            self.view_combo.addItem(label)
        self.view_combo.currentIndexChanged.connect(self._on_view_changed)
        selector_row.addWidget(self.view_combo)
        selector_row.addStretch()
        layout.addLayout(selector_row)

        # Configure pyqtgraph for performance
        pg.setConfigOptions(antialias=False)

        # Create pyqtgraph widget
        self.graphics_widget = pg.GraphicsLayoutWidget()
        layout.addWidget(self.graphics_widget)

        # Connect mouse events for crosshair
        self.graphics_widget.scene().sigMouseMoved.connect(self._on_mouse_moved)
        self.graphics_widget.leaveEvent = self._on_mouse_leave

        # Build initial plots
        self._rebuild_plots()

    def _on_view_changed(self, index: int) -> None:
        """Handle view mode change."""
        if 0 <= index < len(VIEW_MODES):
            _, plot_keys = VIEW_MODES[index]
            self._active_plots = plot_keys
            self._rebuild_plots()

    def _rebuild_plots(self) -> None:
        """Rebuild the plot layout based on active plots."""
        # Clear existing
        self.graphics_widget.clear()
        self._plots.clear()
        self._curves.clear()
        self._overlay_curves.clear()

        # Create plots for each active type
        first_plot = None
        for row, key in enumerate(self._active_plots):
            config = next((c for c in PLOT_CONFIGS if c[0] == key), None)
            if not config:
                continue

            _, title, y_label, unit, color, _ = config

            plot = self.graphics_widget.addPlot(row=row, col=0, title=title)
            plot.setLabel("left", y_label, units=unit)
            plot.setLabel("bottom", "Time (s)")
            plot.showGrid(x=True, y=True, alpha=0.3)

            # Disable SI prefix scaling on axes (no "ks" for kiloseconds)
            plot.getAxis("bottom").enableAutoSIPrefix(False)
            plot.getAxis("left").enableAutoSIPrefix(False)

            # Enable downsampling with peak preservation to handle large datasets
            curve = plot.plot(
                pen=pg.mkPen(color=color, width=2),
                downsample=10,
                downsampleMethod="peak",
            )

            self._plots[key] = plot
            self._curves[key] = curve

            # Link X axes for synchronized panning/zooming
            if first_plot is None:
                first_plot = plot
            else:
                plot.setXLink(first_plot)

        # Re-add any active overlays
        if self._overlay_data:
            self._add_overlay_curves()

        # Add crosshair lines to each plot
        self._setup_crosshairs()

    def update_data(self, buffer: SampleBuffer) -> None:
        """Update plots with new data from buffer."""
        # Store reference for crosshair lookups
        self._current_buffer = buffer

        if len(buffer) == 0:
            return

        times = buffer.times

        for key, curve in self._curves.items():
            config = next((c for c in PLOT_CONFIGS if c[0] == key), None)
            if config:
                _, _, _, _, _, attr = config
                data = getattr(buffer, attr, None)
                if data is not None:
                    curve.setData(times, data)

    def clear(self) -> None:
        """Clear plot data."""
        for curve in self._curves.values():
            curve.setData([], [])

    def set_overlays(self, overlays: list[OverlaySession]) -> None:
        """Set historical session overlays to display behind live data.

        Args:
            overlays: List of OverlaySession objects with pre-loaded data
        """
        # Clear existing overlay curves
        self._remove_overlay_curves()

        # Store new overlay data
        self._overlay_data = overlays

        # Add new curves
        if overlays:
            self._add_overlay_curves()

    def clear_overlays(self) -> None:
        """Remove all overlay curves."""
        self._remove_overlay_curves()
        self._overlay_data = []

    def _remove_overlay_curves(self) -> None:
        """Remove all overlay curves from plots."""
        for session_id, curves_dict in self._overlay_curves.items():
            for plot_key, curve in curves_dict.items():
                if plot_key in self._plots:
                    self._plots[plot_key].removeItem(curve)
        self._overlay_curves.clear()

    def _add_overlay_curves(self) -> None:
        """Add overlay curves for current overlay data."""
        # Map plot keys to overlay data attributes
        key_to_attr = {
            "voltage": "voltages",
            "current": "currents",
            "capacity": "capacities",
            "energy": "energies",
            "power": "powers",
        }

        for i, overlay in enumerate(self._overlay_data):
            color = overlay.color
            session_curves: dict[str, pg.PlotDataItem] = {}

            for plot_key in self._active_plots:
                if plot_key not in self._plots:
                    continue

                attr = key_to_attr.get(plot_key)
                if not attr:
                    continue

                data = getattr(overlay, attr, None)
                if data is None or len(data) == 0:
                    continue

                # Create dashed, semi-transparent pen for overlay
                pen = pg.mkPen(
                    color=color,
                    width=1.5,
                    style=Qt.PenStyle.DashLine,
                )

                # Add curve behind the live curve (insert at beginning)
                curve = self._plots[plot_key].plot(
                    overlay.times,
                    data,
                    pen=pen,
                )
                session_curves[plot_key] = curve

            self._overlay_curves[overlay.session_id] = session_curves

    def _setup_crosshairs(self) -> None:
        """Add crosshair lines and value label to plots."""
        self._crosshair_lines.clear()

        # Add vertical crosshair line to each plot
        for key, plot in self._plots.items():
            vline = pg.InfiniteLine(
                angle=90,
                movable=False,
                pen=pg.mkPen("#888", width=1, style=Qt.PenStyle.DashLine),
            )
            vline.setVisible(False)
            plot.addItem(vline, ignoreBounds=True)
            self._crosshair_lines[key] = vline

        # Add value label to the first plot
        if self._plots:
            first_key = self._active_plots[0]
            first_plot = self._plots.get(first_key)
            if first_plot:
                self._value_label = pg.TextItem(
                    anchor=(0, 1),
                    fill=pg.mkBrush(0, 0, 0, 180),
                )
                self._value_label.setFont(pg.QtGui.QFont("Menlo", 9))
                self._value_label.setVisible(False)
                first_plot.addItem(self._value_label, ignoreBounds=True)

    def _on_mouse_moved(self, pos) -> None:
        """Handle mouse movement for crosshair and tooltip."""
        if not self._plots or self._current_buffer is None:
            return

        if len(self._current_buffer) == 0:
            return

        # Check if mouse is in any plot
        for key, plot in self._plots.items():
            if plot.sceneBoundingRect().contains(pos):
                mouse_point = plot.vb.mapSceneToView(pos)
                x = mouse_point.x()

                # Show crosshair lines in all plots at same x position
                for vline in self._crosshair_lines.values():
                    vline.setPos(x)
                    vline.setVisible(True)

                # Build tooltip with values at this x position
                self._update_value_label(x, mouse_point.y())
                return

        # Mouse not in any plot - hide crosshair
        self._hide_crosshair()

    def _update_value_label(self, x: float, y: float) -> None:
        """Update the value label with data at the given x position."""
        if self._value_label is None or self._current_buffer is None:
            return

        times = self._current_buffer.times
        if len(times) == 0:
            return

        # Find nearest time index
        idx = int(np.abs(times - x).argmin())

        lines = [f"Time: {times[idx]:.1f} s"]

        # Get values for each active plot
        for key in self._active_plots:
            config = next((c for c in PLOT_CONFIGS if c[0] == key), None)
            if not config:
                continue

            _, title, _, unit, color, attr = config
            data = getattr(self._current_buffer, attr, None)
            if data is not None and len(data) > idx:
                value = data[idx]
                lines.append(f"<span style='color:{color}'>{title}: {value:.3f} {unit}</span>")

        # Add overlay values if present
        for overlay in self._overlay_data:
            if len(overlay.times) == 0:
                continue

            # Skip if x is outside this overlay's time range
            t_min, t_max = overlay.times.min(), overlay.times.max()
            if x < t_min or x > t_max:
                continue

            # Find nearest index in overlay data
            overlay_idx = int(np.abs(overlay.times - x).argmin())

            overlay_lines = []
            for key in self._active_plots:
                attr_map = {
                    "voltage": ("voltages", "V"),
                    "current": ("currents", "A"),
                    "capacity": ("capacities", "Ah"),
                    "energy": ("energies", "Wh"),
                    "power": ("powers", "W"),
                }
                if key not in attr_map:
                    continue

                attr, unit = attr_map[key]
                data = getattr(overlay, attr, None)
                if data is not None and len(data) > overlay_idx:
                    value = data[overlay_idx]
                    overlay_lines.append(f"{value:.3f}")

            if overlay_lines:
                lines.append(
                    f"<span style='color:{overlay.color}'>{overlay.label}: {', '.join(overlay_lines)}</span>"
                )

        self._value_label.setHtml("<br>".join(lines))

        # Adjust anchor based on position to prevent running offscreen
        first_key = self._active_plots[0] if self._active_plots else None
        if first_key and first_key in self._plots:
            view_range = self._plots[first_key].viewRange()
            x_range = view_range[0]
            y_range = view_range[1]
            x_mid = (x_range[0] + x_range[1]) / 2
            y_mid = (y_range[0] + y_range[1]) / 2

            # Anchor: (0,0)=top-left, (1,1)=bottom-right
            anchor_x = 1 if x > x_mid else 0  # Right side: anchor right
            anchor_y = 0 if y > y_mid else 1  # Top half: anchor top
            self._value_label.setAnchor((anchor_x, anchor_y))

        self._value_label.setPos(x, y)
        self._value_label.setVisible(True)

    def _on_mouse_leave(self, event) -> None:
        """Hide crosshair when mouse leaves the widget."""
        self._hide_crosshair()

    def _hide_crosshair(self) -> None:
        """Hide crosshair lines and value label."""
        for vline in self._crosshair_lines.values():
            vline.setVisible(False)
        if self._value_label:
            self._value_label.setVisible(False)
