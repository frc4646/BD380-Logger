"""Main application window."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QSplitter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from bd380 import db
from bd380.power import allow_sleep, prevent_sleep

from .config import save_last_device
from .models.app_state import AppState, ConnectionState
from .models.sample_buffer import SampleBuffer
from .widgets.battery_panel import BatteryPanel
from .widgets.comparison_dialog import ComparisonDialog
from .widgets.control_panel import ControlPanel
from .widgets.device_panel import DevicePanel
from .widgets.history_panel import HistoryPanel
from .widgets.plot_widget import PlotWidget, OVERLAY_COLORS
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
        self.showMaximized()

        # Initialize state and workers
        self.state = AppState()
        self.sample_buffer = SampleBuffer(max_samples=3600)
        self.ble_worker = BLEWorker()

        # Session tracking (auto-started on discharge)
        self._session_id: str | None = None
        self._last_sample: Sample | None = None
        self._sample_count = 0
        self._was_discharging = False
        self._pending_data: list[tuple] = []  # Buffer for batch DB writes

        self._setup_ui()
        self._connect_signals()

    def _setup_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        # Top row: controls in horizontal layout
        top_row = QHBoxLayout()
        self.device_panel = DevicePanel()
        self.control_panel = ControlPanel()
        self.battery_panel = BatteryPanel()
        self.compare_btn = QPushButton("Compare Sessions")
        self.compare_btn.clicked.connect(self._show_comparison)

        top_row.addWidget(self.device_panel)
        top_row.addWidget(self.control_panel)
        top_row.addWidget(self.battery_panel)
        top_row.addWidget(self.compare_btn)
        top_row.addStretch()

        # Bottom section: left panel (status + history) | plot (right)
        self.status_panel = StatusPanel()
        self.history_panel = HistoryPanel()
        self.plot_widget = PlotWidget()

        # Left panel: stack status above history
        left_splitter = QSplitter(Qt.Orientation.Vertical)
        left_splitter.addWidget(self.status_panel)
        left_splitter.addWidget(self.history_panel)
        left_splitter.setSizes([200, 400])

        bottom_splitter = QSplitter(Qt.Orientation.Horizontal)
        bottom_splitter.addWidget(left_splitter)
        bottom_splitter.addWidget(self.plot_widget)
        bottom_splitter.setSizes([200, 700])

        # Use vertical splitter for top row vs bottom section
        top_widget = QWidget()
        top_widget.setLayout(top_row)

        main_splitter = QSplitter(Qt.Orientation.Vertical)
        main_splitter.addWidget(top_widget)
        main_splitter.addWidget(bottom_splitter)
        main_splitter.setSizes([100, 600])

        main_layout.addWidget(main_splitter)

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
        self.ble_worker.connection_lost.connect(self._on_connection_lost)
        self.ble_worker.sample_received.connect(self._on_sample)
        self.ble_worker.error.connect(self._on_error)

        # Device panel signals
        self.device_panel.scan_clicked.connect(self._do_scan)
        self.device_panel.connect_clicked.connect(self._do_connect)
        self.device_panel.disconnect_clicked.connect(self._do_disconnect)

        # Control panel signals
        self.control_panel.start_clicked.connect(self._do_start_discharge)
        self.control_panel.stop_clicked.connect(self._do_stop_discharge)

        # Battery panel signals
        self.battery_panel.battery_changed.connect(self._on_battery_changed)
        self.battery_panel.battery_changed.connect(self.history_panel.set_battery)

        # History panel signals
        self.history_panel.overlay_changed.connect(self._on_overlay_changed)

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

        # Session status
        if self._session_id:
            battery = self.battery_panel.selected_battery
            if battery:
                parts.append(f"Recording: {battery.label}")
            else:
                parts.append("Recording session")

        self.status_bar.showMessage(" | ".join(parts))

    # --- Session tracking ---

    def _start_session(self) -> None:
        """Start a new discharge session in the database."""
        if self._session_id is not None:
            return  # Already have an active session

        battery_id = self.battery_panel.selected_battery_id
        device_address = self.state.current_device_address
        settings = self.control_panel.get_settings()

        try:
            with db.connect() as conn:
                self._session_id = db.create_discharge_session(
                    conn,
                    battery_id=battery_id,
                    device_address=device_address,
                    cutoff_V=settings.cutoff_V,
                    current_A=settings.current_A,
                )
                conn.commit()
            self._sample_count = 0
            self._last_sample = None
            self._pending_data = []
            self._update_status_bar()
            # Clear data when starting a new discharge
            self.sample_buffer.clear()
            self.status_panel.clear()
            self.history_panel.clear_selections()
            self.plot_widget.clear_overlays()
        except Exception as e:
            self._on_error(f"Failed to start session: {e}")

    def _flush_pending_data(self) -> None:
        """Flush buffered discharge data to database."""
        if not self._session_id or not self._pending_data:
            return
        try:
            with db.connect() as conn:
                db.insert_discharge_data_batch(conn, self._session_id, self._pending_data)
                conn.commit()
            self._pending_data = []
        except Exception as e:
            self._on_error(f"Failed to save data: {e}")

    def _end_session(self, aborted: bool = False) -> None:
        """End the current discharge session and save final values."""
        if self._session_id is None:
            return

        # Flush any remaining buffered data
        self._flush_pending_data()

        try:
            with db.connect() as conn:
                final_mAh = None
                final_mWh = None
                final_mOhm = None
                final_voltage_mV = None
                duration_s = None

                if self._last_sample is not None:
                    final_mAh = self._last_sample.capacity_mAh
                    final_mWh = self._last_sample.energy_mWh
                    final_mOhm = self._last_sample.resistance_mOhm
                    final_voltage_mV = self._last_sample.voltage_mV
                    duration_s = self._last_sample.elapsed_s

                db.complete_discharge_session(
                    conn,
                    self._session_id,
                    delivered_mAh=final_mAh,
                    delivered_mWh=final_mWh,
                    final_mOhm=final_mOhm,
                    final_voltage_mV=final_voltage_mV,
                    duration_s=duration_s,
                    sample_count=self._sample_count,
                    status="aborted" if aborted else "completed",
                )
                conn.commit()
        except Exception as e:
            self._on_error(f"Failed to save session: {e}")
        finally:
            self._session_id = None
            self._last_sample = None
            self._sample_count = 0
            self._pending_data = []
            self._update_status_bar()
            # Refresh history panel to show new session
            self.history_panel.refresh()

    # --- Async slot wrappers ---

    def _do_scan(self) -> None:
        asyncio.create_task(self.ble_worker.scan_devices(timeout=5.0))

    def _do_connect(self) -> None:
        address = self.device_panel.selected_device_address
        name = self.device_panel.selected_device_name
        if address:
            self.state.current_device_address = address
            self.state.connection_state = ConnectionState.CONNECTING
            # Save device for next time
            save_last_device(address, name or "BD380")
            asyncio.create_task(self._connect_sequence(address))

    async def _connect_sequence(self, address: str) -> None:
        if await self.ble_worker.connect(address):
            await self.ble_worker.start_polling(interval=1.0)

    def _do_disconnect(self) -> None:
        # End any active session before disconnecting
        if self._session_id:
            self._end_session(aborted=True)
        self.state.connection_state = ConnectionState.DISCONNECTING
        asyncio.create_task(self.ble_worker.disconnect())

    def _do_start_discharge(self) -> None:
        settings = self.control_panel.get_settings()
        asyncio.create_task(
            self.ble_worker.start_discharge(
                settings.current_A, settings.cutoff_V, settings.timeout_s
            )
        )

    def _do_stop_discharge(self) -> None:
        asyncio.create_task(self.ble_worker.stop_discharge())

    def _do_reconnect(self) -> None:
        """Attempt to reconnect to last device."""
        asyncio.create_task(self._reconnect_and_resume())

    async def _reconnect_and_resume(self) -> None:
        """Reconnect and resume polling."""
        if await self.ble_worker.reconnect():
            # Resume polling
            await self.ble_worker.start_polling(interval=1.0)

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
        # Prevent system sleep while connected
        prevent_sleep()
        self._update_status_bar()

    def _on_disconnected(self) -> None:
        # Allow system sleep again
        allow_sleep()
        # End any active session
        if self._session_id:
            self._end_session(aborted=True)
        self.state.connection_state = ConnectionState.DISCONNECTED
        self.state.current_device_address = None
        self.status_panel.clear()
        self._was_discharging = False
        self._update_status_bar()

    def _on_connection_lost(self) -> None:
        """Handle unexpected connection loss - auto-reconnect or prompt user."""
        # Don't end the session - we want to resume it
        # Just update state to show we're disconnected
        self.state.connection_state = ConnectionState.DISCONNECTED
        self._update_status_bar()

        last_addr = self.ble_worker.last_address
        if not last_addr:
            return

        # Check if auto-reconnect is enabled
        if self.device_panel.auto_reconnect_enabled:
            self._start_auto_reconnect()
        else:
            self._prompt_manual_reconnect(last_addr)

    def _start_auto_reconnect(self) -> None:
        """Start automatic reconnection attempts."""
        self._reconnect_attempts = 0
        self._max_reconnect_attempts = 10
        self._reconnect_delay = 2.0  # seconds between attempts
        self._do_auto_reconnect_attempt()

    def _do_auto_reconnect_attempt(self) -> None:
        """Attempt a single auto-reconnect."""
        self._reconnect_attempts += 1
        self.status_bar.showMessage(
            f"Auto-reconnecting... (attempt {self._reconnect_attempts}/{self._max_reconnect_attempts})"
        )
        asyncio.create_task(self._auto_reconnect_sequence())

    async def _auto_reconnect_sequence(self) -> None:
        """Async reconnect with retry on failure."""
        success = await self.ble_worker.reconnect()
        if success:
            await self.ble_worker.start_polling(interval=1.0)
            self.status_bar.showMessage("Reconnected successfully", 3000)
        else:
            # Retry if we haven't exceeded max attempts
            if self._reconnect_attempts < self._max_reconnect_attempts:
                await asyncio.sleep(self._reconnect_delay)
                # Check if still disconnected and auto-reconnect still enabled
                if (self.state.connection_state == ConnectionState.DISCONNECTED
                        and self.device_panel.auto_reconnect_enabled):
                    self._do_auto_reconnect_attempt()
            else:
                # Give up and prompt user
                self._prompt_manual_reconnect(self.ble_worker.last_address)

    def _prompt_manual_reconnect(self, address: str) -> None:
        """Show dialog asking user if they want to reconnect."""
        from PySide6.QtWidgets import QMessageBox

        reply = QMessageBox.question(
            self,
            "Connection Lost",
            f"Lost connection to {address}.\n\n"
            "Would you like to reconnect?\n"
            "(Session data will continue from where it left off)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._do_reconnect()

    def _on_sample(self, sample: Sample) -> None:
        # Update state (which updates device state)
        self.state.update_sample(sample)

        # Detect discharge start/stop transitions
        is_discharging = sample.state == 1

        if is_discharging and not self._was_discharging:
            # Discharge just started - begin session
            self._start_session()
        elif not is_discharging and self._was_discharging:
            # Discharge just stopped - end session
            self._end_session(aborted=False)

        self._was_discharging = is_discharging

        # Track data for session
        if self._session_id and is_discharging:
            self._sample_count += 1
            self._last_sample = sample
            # Buffer data point for batch insert
            self._pending_data.append((
                sample.elapsed_s,
                sample.voltage_mV,
                sample.current_mA,
                sample.capacity_mAh,
                sample.energy_mWh,
                sample.temp_C,
                sample.resistance_mOhm,
            ))
            # Flush to DB every 10 points
            if len(self._pending_data) >= 10:
                self._flush_pending_data()

        # Update buffer for plotting
        self.sample_buffer.append(sample)

        # Update live display
        self.status_panel.update_sample(sample)

        # Update plot
        self.plot_widget.update_data(self.sample_buffer)

    def _on_error(self, message: str) -> None:
        self.status_bar.showMessage(f"Error: {message}", 5000)

    def _on_connection_state_changed(self, state: ConnectionState) -> None:
        self.device_panel.set_connection_state(state)
        self.control_panel.set_connection_state(state)
        self._update_status_bar()

    def _on_device_state_changed(self, state) -> None:
        self.control_panel.set_device_state(state)

    def _on_battery_changed(self, battery) -> None:
        """Handle battery selection change."""
        self.control_panel.set_battery_selected(battery is not None)

    def _on_overlay_changed(self, session_ids: list[str]) -> None:
        """Load and display overlay data for selected sessions."""
        if not session_ids:
            self.plot_widget.clear_overlays()
            return

        overlays = self._load_overlay_data(session_ids)
        self.plot_widget.set_overlays(overlays)

    def _load_overlay_data(self, session_ids: list[str]) -> list:
        """Load discharge data from database for overlaying."""
        import numpy as np
        from .models.overlay_data import OverlaySession

        overlays = []
        try:
            with db.connect() as conn:
                for i, session_id in enumerate(session_ids[:4]):
                    session = db.get_discharge_session(conn, session_id)
                    data = db.get_discharge_data(conn, session_id)

                    if not session or not data:
                        continue

                    # Build label
                    battery = None
                    if session.battery_id:
                        battery = db.get_battery_by_id(conn, session.battery_id)
                    battery_name = battery.label if battery else "Unknown"
                    # Convert UTC to local time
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
                    label = f"{battery_name} ({date_str})"

                    # Extract and scale arrays (convert to V, A, Ah, Wh, W)
                    times = np.array([d["elapsed_s"] for d in data], dtype=np.float64)
                    voltages = np.array([d["voltage_mV"] * 0.001 for d in data], dtype=np.float64)
                    currents = np.array([d["current_mA"] * 0.001 for d in data], dtype=np.float64)
                    capacities = np.array([d["capacity_mAh"] * 0.001 for d in data], dtype=np.float64)  # mAh -> Ah
                    energies = np.array([d["energy_mWh"] * 0.001 for d in data], dtype=np.float64)  # mWh -> Wh
                    powers = voltages * currents

                    color = OVERLAY_COLORS[i % len(OVERLAY_COLORS)]

                    overlay = OverlaySession(
                        session_id=session_id,
                        label=label,
                        color=color,
                        times=times,
                        voltages=voltages,
                        currents=currents,
                        capacities=capacities,
                        energies=energies,
                        powers=powers,
                    )
                    overlays.append(overlay)
        except Exception as e:
            self._on_error(f"Failed to load overlay: {e}")

        return overlays

    def _show_comparison(self) -> None:
        """Show the session comparison dialog."""
        dialog = ComparisonDialog(self)
        dialog.exec()

    def closeEvent(self, event) -> None:
        """Clean up on window close."""
        # End any active session
        if self._session_id:
            self._end_session(aborted=True)

        # Disconnect (synchronously schedule the task)
        if self.ble_worker.is_connected:
            asyncio.create_task(self.ble_worker.disconnect())

        # Ensure sleep is allowed when closing
        allow_sleep()

        event.accept()
