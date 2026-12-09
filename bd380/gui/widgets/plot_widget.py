"""Real-time plot widget using pyqtgraph."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)
import pyqtgraph as pg

from .. import plot_theme
from ..config import get_setting, set_setting

if TYPE_CHECKING:
    from ...reference import ReferenceCurve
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

# X axis modes: (label, data attribute, scale, axis label, unit)
X_MODES = [
    ("Time", "times", 1 / 60, "Time", "min"),
    ("Capacity", "capacities", 1.0, "Capacity", "Ah"),
    ("Energy", "energies", 1.0, "Energy", "Wh"),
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

    full_screen_toggled = Signal()  # the Full Screen button was clicked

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
        self._markers: dict[str, pg.ScatterPlotItem] = {}
        self._labels: dict[str, pg.TextItem] = {}
        self._current_buffer: SampleBuffer | None = None
        self._x_mode = 0
        # Reference ("ideal") curve for the run's test settings, drawn on the voltage plot
        self._reference: ReferenceCurve | None = None
        self._reference_curve: pg.PlotDataItem | None = None
        self._show_reference = bool(get_setting("show_reference", True))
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
        selector_row.addSpacing(16)
        selector_row.addWidget(QLabel("X axis:"))
        self.x_combo = QComboBox()
        for label, _, _, axis_label, unit in X_MODES:
            self.x_combo.addItem(f"{label} ({unit})")
        self.x_combo.setToolTip("Plot against capacity to compare runs at different currents")
        self.x_combo.currentIndexChanged.connect(self._on_x_mode_changed)
        selector_row.addWidget(self.x_combo)
        selector_row.addSpacing(16)
        self.reference_check = QCheckBox("Reference")
        self.reference_check.setChecked(self._show_reference)
        self.reference_check.setToolTip(
            "Show what a typical healthy battery does on this test (voltage plot)"
        )
        self.reference_check.toggled.connect(self._on_reference_toggled)
        selector_row.addWidget(self.reference_check)
        selector_row.addStretch()
        self.full_screen_btn = QPushButton()
        self.full_screen_btn.clicked.connect(self.full_screen_toggled)
        selector_row.addWidget(self.full_screen_btn)
        self.set_full_screen(False)
        layout.addLayout(selector_row)

        # Configure pyqtgraph for performance
        pg.setConfigOptions(antialias=False)

        # Create pyqtgraph widget
        self.graphics_widget = pg.GraphicsLayoutWidget()
        plot_theme.register(self.graphics_widget)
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

    def _on_x_mode_changed(self, index: int) -> None:
        if 0 <= index < len(X_MODES):
            self._x_mode = index
            self._rebuild_plots()
            if self._current_buffer is not None:
                self.update_data(self._current_buffer)

    def _x(self, source) -> np.ndarray:
        """X values for a SampleBuffer or OverlaySession in the current x mode."""
        _, attr, scale, _, _ = X_MODES[self._x_mode]
        values = np.asarray(getattr(source, attr), dtype=np.float64)
        return values * scale if scale != 1.0 else values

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
            _, _, _, x_label, x_unit = X_MODES[self._x_mode]
            plot.setLabel("bottom", f"{x_label} ({x_unit})")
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

        self._reference_curve = None
        self._draw_reference()

        # Add crosshair lines to each plot
        self._setup_crosshairs()

    def update_data(self, buffer: SampleBuffer) -> None:
        """Update plots with new data from buffer."""
        # Store reference for crosshair lookups
        self._current_buffer = buffer

        if len(buffer) == 0:
            return

        times = self._x(buffer)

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

    def set_full_screen(self, on: bool) -> None:
        """Label the button for the window's current mode."""
        self.full_screen_btn.setText("Exit Full Screen" if on else "Full Screen")
        self.full_screen_btn.setToolTip(
            "Back to the normal layout (Esc)" if on else "Show only the graphs, full screen"
        )

    # --- reference curve ---

    def set_reference(self, curve: ReferenceCurve | None) -> None:
        """Show ``curve`` as the reference on the voltage plot (None removes it)."""
        self._reference = curve
        self._draw_reference()

    def _on_reference_toggled(self, checked: bool) -> None:
        self._show_reference = checked
        set_setting("show_reference", checked)
        self._draw_reference()

    def _reference_xs(self) -> np.ndarray:
        """The reference's x values in the current x mode (min, Ah or Wh)."""
        ref = self._reference
        attr = X_MODES[self._x_mode][1]
        if attr == "times":
            return ref.minutes()
        if attr == "energies":
            return ref.wh()
        return ref.ah

    def _draw_reference(self) -> None:
        plot = self._plots.get("voltage")
        if plot is None:
            return
        if self._reference_curve is not None:
            plot.removeItem(self._reference_curve)
            self._reference_curve = None
        if plot.legend is not None:
            plot.legend.clear()
        if not self._show_reference or self._reference is None:
            return
        color = QColor(plot_theme.colors()[1])
        color.setAlpha(150)
        if plot.legend is None:
            plot.addLegend(offset=(-10, 10))
        self._reference_curve = plot.plot(
            self._reference_xs(), self._reference.volts,
            pen=pg.mkPen(color=color, width=3, style=Qt.PenStyle.DashDotLine),
            name=self._reference.title,
        )
        self._reference_curve.setZValue(-10)  # behind runs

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
                    self._x(overlay),
                    data,
                    pen=pen,
                )
                session_curves[plot_key] = curve

            self._overlay_curves[overlay.session_id] = session_curves

    # --- hover cursor ---

    def _setup_crosshairs(self) -> None:
        """A vertical cursor, a marker per curve, and a value readout for each plot."""
        self._crosshair_lines.clear()
        self._markers: dict[str, pg.ScatterPlotItem] = {}
        self._labels: dict[str, pg.TextItem] = {}
        for key, plot in self._plots.items():
            vline = pg.InfiniteLine(
                angle=90, movable=False,
                pen=pg.mkPen("#888", width=1, style=Qt.PenStyle.DashLine),
            )
            vline.setVisible(False)
            plot.addItem(vline, ignoreBounds=True)
            self._crosshair_lines[key] = vline

            markers = pg.ScatterPlotItem(size=9, pen=pg.mkPen("w", width=1.5))
            markers.setZValue(20)
            plot.addItem(markers, ignoreBounds=True)
            self._markers[key] = markers

            label = pg.TextItem(anchor=(0, 1), fill=pg.mkBrush(0, 0, 0, 190))
            label.setFont(pg.QtGui.QFont("Menlo", 9))
            label.setZValue(30)
            label.setVisible(False)
            plot.addItem(label, ignoreBounds=True)
            self._labels[key] = label

    def _series(self) -> list[tuple[str, str, object, np.ndarray, bool]]:
        """Every curve on the plots: (name, color, source, xs, is_reference)."""
        series = []
        buffer = self._current_buffer
        if buffer is not None and len(buffer) > 0:
            series.append(("This run", "#2ecc71", buffer, self._x(buffer), False))
        for overlay in self._overlay_data:
            if len(overlay.times):
                series.append((overlay.label, overlay.color, overlay, self._x(overlay), False))
        if self._show_reference and self._reference is not None and "voltage" in self._plots:
            series.append(("Reference", plot_theme.colors()[1].name(), self._reference,
                           self._reference_xs(), True))
        return series

    @staticmethod
    def _nearest(xs: np.ndarray, x: float) -> int | None:
        """Index of the sample nearest ``x``, or None when ``x`` is outside the curve."""
        if len(xs) == 0 or x < xs[0] or x > xs[-1]:
            return None
        i = int(np.searchsorted(xs, x))
        if i >= len(xs):
            return len(xs) - 1
        if i > 0 and x - xs[i - 1] < xs[i] - x:
            return i - 1
        return i

    def _on_mouse_moved(self, pos) -> None:
        """Move the cursor to the mouse and mark every curve along it."""
        hovered = next(
            (key for key, plot in self._plots.items() if plot.sceneBoundingRect().contains(pos)),
            None,
        )
        if hovered is None:
            self._hide_crosshair()
            return
        mouse = self._plots[hovered].vb.mapSceneToView(pos)
        x = mouse.x()
        for vline in self._crosshair_lines.values():
            vline.setPos(x)
            vline.setVisible(True)

        _, _, _, x_label, x_unit = X_MODES[self._x_mode]
        lines = [f"<b>{x_label}: {x:.2f} {x_unit}</b>"]
        spots: dict[str, list[dict]] = {key: [] for key in self._plots}
        ref_v = None
        rows = []
        for name, color, source, xs, is_reference in self._series():
            idx = self._nearest(xs, x)
            if idx is None:
                continue
            values = []
            for key in self._active_plots:
                config = next((c for c in PLOT_CONFIGS if c[0] == key), None)
                if config is None or key not in self._plots:
                    continue
                _, title, _, unit, _, attr = config
                if is_reference:
                    if key != "voltage":
                        continue
                    data = source.volts
                else:
                    data = getattr(source, attr, None)
                if data is None or len(data) <= idx:
                    continue
                value = float(data[idx])
                spots[key].append({"pos": (float(xs[idx]), value), "brush": pg.mkBrush(color)})
                if key == "voltage" and is_reference:
                    ref_v = value
                values.append((key, value, unit))
            if values:
                rows.append((name, color, values))

        for name, color, values in rows:
            parts = []
            for key, value, unit in values:
                text = f"{value:.3f} {unit}" if unit in ("V", "A") else f"{value:.2f} {unit}"
                if key == "voltage" and ref_v is not None and name != "Reference":
                    text += f" ({value - ref_v:+.2f} vs ref)"
                parts.append(text)
            lines.append(f"<span style='color:{color}'>{name}: {' · '.join(parts)}</span>")

        for key, markers in self._markers.items():
            markers.setData(spots[key])
            markers.setVisible(bool(spots[key]))

        for key, label in self._labels.items():
            label.setVisible(key == hovered)
        label = self._labels[hovered]
        plot_theme.style_readout(label)
        label.setHtml("<br>".join(lines))
        plot_theme.place_readout(label, self._plots[hovered], x, mouse.y())

    def _on_mouse_leave(self, event) -> None:
        """Hide the cursor when the mouse leaves the widget."""
        self._hide_crosshair()

    def _hide_crosshair(self) -> None:
        for vline in self._crosshair_lines.values():
            vline.setVisible(False)
        for markers in getattr(self, "_markers", {}).values():
            markers.setVisible(False)
        for label in getattr(self, "_labels", {}).values():
            label.setVisible(False)
