"""Real-time plot widget using pyqtgraph."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget
import pyqtgraph as pg

if TYPE_CHECKING:
    from ..models.sample_buffer import SampleBuffer


# Plot configuration: key -> (title, y_label, unit, color, buffer_attr)
PLOT_CONFIGS = [
    ("voltage", "Voltage", "Voltage", "V", "#2ecc71", "voltages"),
    ("current", "Current", "Current", "A", "#e74c3c", "currents"),
    ("capacity", "Capacity", "Capacity", "mAh", "#3498db", "capacities"),
    ("energy", "Energy", "Energy", "mWh", "#f39c12", "energies"),
    ("power", "Power", "Power", "W", "#9b59b6", "powers"),
]

# Preset view modes
VIEW_MODES = [
    ("V + I", ["voltage", "current"]),
    ("V + I + P", ["voltage", "current", "power"]),
    ("Capacity + Energy", ["capacity", "energy"]),
    ("All", ["voltage", "current", "capacity", "energy", "power"]),
]


class PlotWidget(QWidget):
    """Real-time plot with selectable graph types."""

    def __init__(self) -> None:
        super().__init__()
        self._plots: dict[str, pg.PlotItem] = {}
        self._curves: dict[str, pg.PlotDataItem] = {}
        self._active_plots: list[str] = ["voltage", "current"]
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

        # Create plots for each active type
        first_plot = None
        for row, key in enumerate(self._active_plots):
            config = next((c for c in PLOT_CONFIGS if c[0] == key), None)
            if not config:
                continue

            _, title, y_label, unit, color, _ = config

            plot = self.graphics_widget.addPlot(row=row, col=0, title=title)
            plot.setLabel("left", y_label, units=unit)
            plot.setLabel("bottom", "Time", units="s")
            plot.showGrid(x=True, y=True, alpha=0.3)

            curve = plot.plot(pen=pg.mkPen(color=color, width=2))

            self._plots[key] = plot
            self._curves[key] = curve

            # Link X axes for synchronized panning/zooming
            if first_plot is None:
                first_plot = plot
            else:
                plot.setXLink(first_plot)

    def update_data(self, buffer: SampleBuffer) -> None:
        """Update plots with new data from buffer."""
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
