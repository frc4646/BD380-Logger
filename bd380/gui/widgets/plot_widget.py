"""Real-time plot widget using pyqtgraph."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QVBoxLayout, QWidget
import pyqtgraph as pg

if TYPE_CHECKING:
    from ..models.sample_buffer import SampleBuffer


class PlotWidget(QWidget):
    """Real-time plot showing voltage and current over time."""

    def __init__(self) -> None:
        super().__init__()
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Configure pyqtgraph for performance
        pg.setConfigOptions(
            antialias=False,  # Faster rendering
        )

        # Create pyqtgraph widget with two subplots
        self.graphics_widget = pg.GraphicsLayoutWidget()
        layout.addWidget(self.graphics_widget)

        # Voltage plot (top)
        self.voltage_plot = self.graphics_widget.addPlot(row=0, col=0, title="Voltage")
        self.voltage_plot.setLabel("left", "Voltage", units="V")
        self.voltage_plot.setLabel("bottom", "Time", units="s")
        self.voltage_plot.showGrid(x=True, y=True, alpha=0.3)
        self.voltage_curve = self.voltage_plot.plot(
            pen=pg.mkPen(color="#2ecc71", width=2)
        )

        # Current plot (bottom)
        self.current_plot = self.graphics_widget.addPlot(row=1, col=0, title="Current")
        self.current_plot.setLabel("left", "Current", units="A")
        self.current_plot.setLabel("bottom", "Time", units="s")
        self.current_plot.showGrid(x=True, y=True, alpha=0.3)
        self.current_curve = self.current_plot.plot(
            pen=pg.mkPen(color="#e74c3c", width=2)
        )

        # Link X axes for synchronized panning/zooming
        self.current_plot.setXLink(self.voltage_plot)

    def update_data(self, buffer: SampleBuffer) -> None:
        """Update plots with new data from buffer."""
        if len(buffer) == 0:
            return

        times = buffer.times
        self.voltage_curve.setData(times, buffer.voltages)
        self.current_curve.setData(times, buffer.currents)

    def clear(self) -> None:
        """Clear plot data."""
        self.voltage_curve.setData([], [])
        self.current_curve.setData([], [])
