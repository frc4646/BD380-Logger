"""Main application window."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QSplitter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from bd380.recorder import Recorder

from .models.app_state import AppState, ConnectionState
from .models.sample_buffer import SampleBuffer
from .widgets.control_panel import ControlPanel
from .widgets.device_panel import DevicePanel
from .widgets.plot_widget import PlotWidget
from .widgets.recording_panel import RecordingPanel
from .widgets.status_panel import StatusPanel
from .workers.ble_worker import BLEWorker

if TYPE_CHECKING:
    from bd380.protocol import Sample


class MainWindow(QMainWindow):
    """Main application window for BD380 Logger."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("BD380 Battery Discharger Logger")
        self.setMinimumSize(900, 700)

        # Initialize state and workers
        self.state = AppState()
        self.sample_buffer = SampleBuffer(max_samples=3600)
        self.ble_worker = BLEWorker()
        self._recorder: Recorder | None = None

        self._setup_ui()
        self._connect_signals()

    def _setup_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        # Top section: controls and status in horizontal layout
        top_section = QHBoxLayout()

        # Left column: device + control + recording
        left_column = QVBoxLayout()
        self.device_panel = DevicePanel()
        self.control_panel = ControlPanel()
        self.recording_panel = RecordingPanel()
        left_column.addWidget(self.device_panel)
        left_column.addWidget(self.control_panel)
        left_column.addWidget(self.recording_panel)
        left_column.addStretch()

        # Right column: live values
        self.status_panel = StatusPanel()

        top_section.addLayout(left_column, stretch=1)
        top_section.addWidget(self.status_panel, stretch=1)

        # Bottom section: plot (takes most space)
        self.plot_widget = PlotWidget()

        # Use splitter for resizable sections
        splitter = QSplitter(Qt.Orientation.Vertical)
        top_widget = QWidget()
        top_widget.setLayout(top_section)
        splitter.addWidget(top_widget)
        splitter.addWidget(self.plot_widget)
        splitter.setSizes([250, 450])

        main_layout.addWidget(splitter)

        # Status bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self._update_status_bar()

    def _connect_signals(self) -> None:
        # BLE worker signals
        self.ble_worker.scan_started.connect(self._on_scan_started)
        self.ble_worker.scan_complete.connect(self._on_scan_complete)
        self.ble_worker.connecting.connect(self._on_connecting)
        self.ble_worker.connected.connect(self._on_connected)
        self.ble_worker.disconnected.connect(self._on_disconnected)
        self.ble_worker.sample_received.connect(self._on_sample)
        self.ble_worker.error.connect(self._on_error)

        # Device panel signals
        self.device_panel.scan_clicked.connect(self._do_scan)
        self.device_panel.connect_clicked.connect(self._do_connect)
        self.device_panel.disconnect_clicked.connect(self._do_disconnect)

        # Control panel signals
        self.control_panel.start_clicked.connect(self._do_start_discharge)
        self.control_panel.stop_clicked.connect(self._do_stop_discharge)

        # Recording panel signals
        self.recording_panel.start_clicked.connect(self._start_recording)
        self.recording_panel.stop_clicked.connect(self._stop_recording)

        # State signals
        self.state.connection_state_changed.connect(self._on_connection_state_changed)
        self.state.device_state_changed.connect(self._on_device_state_changed)

    def _update_status_bar(self) -> None:
        """Update status bar text."""
        parts = []

        # Connection status
        if self.state.connection_state == ConnectionState.CONNECTED:
            addr = self.state.current_device_address or "?"
            parts.append(f"Connected: {addr}")
        else:
            parts.append("Disconnected")

        # Recording status
        if self._recorder is not None:
            parts.append(f"Recording: {self._recorder.jsonl_path.name}")

        self.status_bar.showMessage(" | ".join(parts))

    # --- Async slot wrappers ---

    def _do_scan(self) -> None:
        asyncio.create_task(self.ble_worker.scan_devices(timeout=5.0))

    def _do_connect(self) -> None:
        address = self.device_panel.selected_device_address
        if address:
            self.state.current_device_address = address
            self.state.connection_state = ConnectionState.CONNECTING
            asyncio.create_task(self._connect_sequence(address))

    async def _connect_sequence(self, address: str) -> None:
        if await self.ble_worker.connect(address):
            await self.ble_worker.start_polling(interval=1.0)

    def _do_disconnect(self) -> None:
        self.state.connection_state = ConnectionState.DISCONNECTING
        asyncio.create_task(self.ble_worker.disconnect())

    def _do_start_discharge(self) -> None:
        settings = self.control_panel.get_settings()
        asyncio.create_task(
            self.ble_worker.start_discharge(settings.current_A, settings.cutoff_V)
        )

    def _do_stop_discharge(self) -> None:
        asyncio.create_task(self.ble_worker.stop_discharge())

    def _start_recording(self, path: str) -> None:
        """Start recording samples to file."""
        if self._recorder is not None:
            return
        try:
            self._recorder = Recorder(Path(path))
            self._recorder.__enter__()
            self.state.is_recording = True
            self.recording_panel.set_recording(True)
            self._update_status_bar()
        except Exception as e:
            self._on_error(f"Failed to start recording: {e}")
            self._recorder = None

    def _stop_recording(self) -> None:
        """Stop recording samples."""
        if self._recorder is not None:
            try:
                self._recorder.__exit__(None, None, None)
            except Exception:
                pass
            self._recorder = None
        self.state.is_recording = False
        self.recording_panel.set_recording(False)
        self._update_status_bar()

    # --- Signal handlers ---

    def _on_scan_started(self) -> None:
        self.device_panel.set_scanning(True)

    def _on_scan_complete(self, devices: list) -> None:
        self.device_panel.set_scanning(False)
        self.device_panel.update_devices(devices)

    def _on_connecting(self) -> None:
        self.state.connection_state = ConnectionState.CONNECTING

    def _on_connected(self) -> None:
        self.state.connection_state = ConnectionState.CONNECTED
        self._update_status_bar()

    def _on_disconnected(self) -> None:
        self.state.connection_state = ConnectionState.DISCONNECTED
        self.state.current_device_address = None
        self.status_panel.clear()
        self._update_status_bar()

    def _on_sample(self, sample: Sample) -> None:
        # Update state (which updates device state)
        self.state.update_sample(sample)

        # Update buffer for plotting
        self.sample_buffer.append(sample)

        # Update live display
        self.status_panel.update_sample(sample)

        # Update plot
        self.plot_widget.update_data(self.sample_buffer)

        # Write to recorder if active
        if self._recorder is not None:
            try:
                self._recorder.write(sample)
            except Exception as e:
                self._on_error(f"Recording error: {e}")

    def _on_error(self, message: str) -> None:
        self.status_bar.showMessage(f"Error: {message}", 5000)

    def _on_connection_state_changed(self, state: ConnectionState) -> None:
        self.device_panel.set_connection_state(state)
        self.control_panel.set_connection_state(state)
        self._update_status_bar()

    def _on_device_state_changed(self, state) -> None:
        self.control_panel.set_device_state(state)

    def closeEvent(self, event) -> None:
        """Clean up on window close."""
        # Stop recording
        self._stop_recording()

        # Disconnect (synchronously schedule the task)
        if self.ble_worker.is_connected:
            asyncio.create_task(self.ble_worker.disconnect())

        event.accept()
