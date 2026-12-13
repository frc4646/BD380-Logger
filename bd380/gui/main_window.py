"""Main application window."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QSystemTrayIcon,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from bd380 import db, health, reference
from bd380.power import allow_sleep, prevent_sleep
from bd380.session import (
    APP_CLOSED,
    DISCONNECTED,
    END_REASON_LABELS,
    SessionEnded,
    SessionRecorder,
    SessionStarted,
)

from .config import get_setting, save_last_device, set_setting
from .formatting import duration, is_full_test, local_datetime
from .icon import app_icon
from .models.app_state import AppState, ConnectionState
from .models.overlay_data import OverlaySession
from .models.sample_buffer import SampleBuffer
from .widgets.battery_panel import BatteryPanel
from .widgets.comparison_dialog import ComparisonDialog
from .widgets.control_panel import ControlPanel
from .widgets.device_panel import DevicePanel
from .widgets.health_dialog import BatteryHealthDialog
from .widgets.history_panel import HistoryPanel
from .widgets.log_pane import LogPane, QtLogHandler
from .widgets.plot_widget import OVERLAY_COLORS, PlotWidget
from .widgets.status_panel import StatusPanel
from .widgets.summary_dialog import SessionSummaryDialog
from .workers.ble_worker import BLEWorker

if TYPE_CHECKING:
    from bd380.models import DischargeSession
    from bd380.protocol import Sample

SIDEBAR_WIDTH = 360
LAYOUT_KEYS = ("window_geometry", "window_state", "main_splitter", "right_splitter")


class MainWindow(QMainWindow):
    """Main application window for BD380 Logger."""

    def __init__(self, sim: bool = False) -> None:
        super().__init__()
        title = "BD380 Logger"
        self.setWindowTitle(f"{title} — Simulator" if sim else title)
        self.setMinimumSize(1000, 700)

        self.state = AppState()
        self.sample_buffer = SampleBuffer()
        self.ble_worker = BLEWorker(sim=sim)
        self._sim = sim
        self._health_dialog: BatteryHealthDialog | None = None
        # Full-screen graphs: what to put back on exit (None when not full screen)
        self._graphs_restore: dict | None = None
        # Reference curves by (current, cutoff); they read every sample, so cache them.
        self._reference_cache: dict[health.Conditions, reference.ReferenceCurve | None] = {}

        # One long-lived DB connection; sessions auto-start when the device discharges.
        self.conn = db.open_db()
        recovered = db.recover_orphaned_sessions(self.conn)
        self.recorder = SessionRecorder(self.conn)

        self._setup_ui()
        self._setup_menus()
        self._connect_signals()
        self._setup_tray()
        self._setup_logging()

        # Restore the last battery and sync everything that depends on the selection.
        self.battery_panel.select_battery(get_setting("last_battery_id"))
        self._on_battery_changed(self.battery_panel.selected_battery)
        self._refresh_reference()

        if sim:
            from bd380 import sim as simulator
            from bd380.transport import Discovered

            self.device_panel.update_devices([
                Discovered(simulator.SIM_ADDRESS, simulator.SIM_NAME, -40, [])
            ])
            self.log.add("Simulator mode: no Bluetooth is used", "warning")
        if self.device_panel.auto_connect_enabled and self.device_panel.selected_device_address:
            QTimer.singleShot(300, self._do_connect)

        if recovered:
            self._event(f"Closed {len(recovered)} unfinished run(s) from a previous session", "warning")

    # --- layout ---

    def _setup_ui(self) -> None:
        # Toolbar: device connection
        self.device_panel = DevicePanel()
        toolbar = QToolBar("Device")
        self.toolbar = toolbar
        toolbar.setObjectName("device_toolbar")
        toolbar.setMovable(False)
        toolbar.addWidget(self.device_panel)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)
        self.compare_btn = QPushButton("Compare Sessions")
        self.compare_btn.setToolTip("Plot past sessions from any batteries against each other")
        self.compare_btn.clicked.connect(self._show_comparison)
        self.health_btn = QPushButton("Battery Health")
        self.health_btn.setToolTip("Every battery rated against the fleet, with trends")
        self.health_btn.clicked.connect(self._show_health)
        toolbar.addWidget(self.compare_btn)
        toolbar.addWidget(self.health_btn)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)

        # Sidebar: battery, run settings, live values
        self.battery_panel = BatteryPanel(self.conn)
        self.control_panel = ControlPanel()
        self.status_panel = StatusPanel()
        sidebar = QWidget()
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(0, 0, 4, 0)
        side_layout.addWidget(self.battery_panel)
        side_layout.addWidget(self.control_panel)
        side_layout.addWidget(self.status_panel)
        side_layout.addStretch()
        scroll = QScrollArea()
        self.sidebar = scroll
        scroll.setWidget(sidebar)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(SIDEBAR_WIDTH)
        scroll.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)

        # Right: plot above history
        self.plot_widget = PlotWidget()
        self.plot_widget.full_screen_toggled.connect(self._toggle_full_screen_graphs)
        self.history_panel = HistoryPanel(
            self.conn,
            batteries=lambda: self.battery_panel.batteries,
            active_session=lambda: self.recorder.session_id,
        )
        self.right_splitter = QSplitter(Qt.Orientation.Vertical)
        self.right_splitter.addWidget(self.plot_widget)
        self.right_splitter.addWidget(self.history_panel)
        self.right_splitter.setStretchFactor(0, 3)
        self.right_splitter.setStretchFactor(1, 1)
        self.right_splitter.setSizes([520, 220])

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.addWidget(scroll)
        self.main_splitter.addWidget(self.right_splitter)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setCollapsible(0, False)
        self.main_splitter.setSizes([SIDEBAR_WIDTH, 900])
        self.setCentralWidget(self.main_splitter)

        # Event log dock
        self.log = LogPane()
        self.log_dock = QDockWidget("Event Log", self)
        self.log_dock.setObjectName("event_log")
        self.log_dock.setWidget(self.log)
        self.log_dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetClosable
            | QDockWidget.DockWidgetFeature.DockWidgetMovable
        )
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.log_dock)
        self.resizeDocks([self.log_dock], [110], Qt.Orientation.Vertical)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self._update_status_bar()

    def _setup_menus(self) -> None:
        menubar = self.menuBar()

        device = menubar.addMenu("&Device")
        self.scan_action = device.addAction("Scan for Devices", self._do_scan)
        self.scan_action.setShortcut(QKeySequence("Ctrl+R"))
        self.connect_action = device.addAction("Connect", self.device_panel.connect_btn.click)
        self.connect_action.setShortcut(QKeySequence("Ctrl+K"))
        device.addSeparator()
        device.addAction(self.device_panel.auto_connect_action)
        device.addAction(self.device_panel.auto_reconnect_action)

        battery = menubar.addMenu("&Battery")
        battery.addAction("Add Battery…", self.battery_panel._add_battery)
        self.edit_battery_action = battery.addAction("Edit Battery…", self.battery_panel._edit_battery)
        battery.addSeparator()
        self.beak_action = battery.addAction("Beak Reading…", self.battery_panel.record_beak)
        battery.addSeparator()
        health = battery.addAction("Battery Health…", self._show_health)
        health.setShortcut(QKeySequence("Ctrl+Shift+H"))  # ⌘H is Hide on macOS

        view = menubar.addMenu("&View")
        compare = view.addAction("Compare Sessions…", self._show_comparison)
        compare.setShortcut(QKeySequence("Ctrl+Shift+C"))  # ⌘M is Minimize on macOS
        log_action = self.log_dock.toggleViewAction()
        log_action.setText("Event Log")
        log_action.setShortcut(QKeySequence("Ctrl+L"))
        view.addAction(log_action)
        view.addSeparator()
        self.full_screen_action = view.addAction(
            "Full Screen Graphs", self._toggle_full_screen_graphs
        )
        # ⌃⌘F on macOS, F11 elsewhere; Esc also leaves.
        self.full_screen_action.setShortcut(QKeySequence(QKeySequence.StandardKey.FullScreen))
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape.activated.connect(self._exit_full_screen_graphs)
        self._escape.setEnabled(False)  # only while full screen
        view.addSeparator()
        view.addAction("Reset Layout", self._reset_layout)

    def _connect_signals(self) -> None:
        w = self.ble_worker
        w.scan_started.connect(self._on_scan_started)
        w.scan_complete.connect(self._on_scan_complete)
        w.connecting.connect(self._on_connecting)
        w.connected.connect(self._on_connected)
        w.disconnected.connect(self._on_disconnected)
        w.connect_failed.connect(self._on_connect_failed)
        w.connection_lost.connect(self._on_connection_lost)
        w.sample_received.connect(self._on_sample)
        w.error.connect(self._on_error)

        self.device_panel.scan_clicked.connect(self._do_scan)
        self.device_panel.connect_clicked.connect(self._do_connect)
        self.device_panel.disconnect_clicked.connect(self._do_disconnect)

        self.control_panel.start_clicked.connect(self._do_start_discharge)
        self.control_panel.stop_clicked.connect(self._do_stop_discharge)
        self.control_panel.settings_changed.connect(self._refresh_reference)

        self.battery_panel.battery_changed.connect(self._on_battery_changed)
        self.battery_panel.log_changed.connect(self._on_battery_log_changed)

        self.history_panel.overlay_changed.connect(self._on_overlay_changed)
        self.history_panel.details_requested.connect(self._show_details)
        self.history_panel.sessions_changed.connect(self._on_sessions_changed)

        self.state.connection_state_changed.connect(self._on_connection_state_changed)
        self.state.device_state_changed.connect(self._on_device_state_changed)

    def _setup_logging(self) -> None:
        """Send library warnings (bleak, bd380) to the event log."""
        self._log_handler = QtLogHandler(self.log)
        for name in ("bleak", "bd380"):
            logging.getLogger(name).addHandler(self._log_handler)

    # --- window layout persistence ---

    def show_initial(self) -> None:
        """Show with the saved size and layout, or maximized the first time."""
        geometry = get_setting("window_geometry")
        if geometry and self.restoreGeometry(QByteArray.fromBase64(geometry.encode())):
            for key, widget in (("main_splitter", self.main_splitter),
                                ("right_splitter", self.right_splitter)):
                if value := get_setting(key):
                    widget.restoreState(QByteArray.fromBase64(value.encode()))
            if value := get_setting("window_state"):
                self.restoreState(QByteArray.fromBase64(value.encode()))
            self.show()
        else:
            self.showMaximized()

    def _save_layout(self) -> None:
        def b64(data: QByteArray) -> str:
            return bytes(data.toBase64()).decode()

        set_setting("window_geometry", b64(self.saveGeometry()))
        set_setting("window_state", b64(self.saveState()))
        set_setting("main_splitter", b64(self.main_splitter.saveState()))
        set_setting("right_splitter", b64(self.right_splitter.saveState()))

    # --- full-screen graphs ---

    def _toggle_full_screen_graphs(self) -> None:
        if self._graphs_restore is None:
            self._enter_full_screen_graphs()
        else:
            self._exit_full_screen_graphs()

    def _enter_full_screen_graphs(self) -> None:
        """Fill the screen with the graphs: no sidebar, history, log, toolbar or status bar."""
        if self._graphs_restore is not None:
            return
        self._graphs_restore = {
            "state": self.windowState(),
            "log": self.log_dock.isVisible(),
            "right_splitter": self.right_splitter.saveState(),
        }
        for widget in (self.sidebar, self.history_panel, self.log_dock, self.toolbar,
                       self.status_bar):
            widget.hide()
        self.showFullScreen()
        self._escape.setEnabled(True)
        self.full_screen_action.setText("Exit Full Screen Graphs")
        self.plot_widget.set_full_screen(True)

    def _exit_full_screen_graphs(self) -> None:
        restore = self._graphs_restore
        if restore is None:
            return
        self._graphs_restore = None
        for widget in (self.sidebar, self.history_panel, self.toolbar, self.status_bar):
            widget.show()
        self.log_dock.setVisible(restore["log"])
        self.right_splitter.restoreState(restore["right_splitter"])
        self.setWindowState(restore["state"])
        self._escape.setEnabled(False)
        self.full_screen_action.setText("Full Screen Graphs")
        self.plot_widget.set_full_screen(False)

    def _reset_layout(self) -> None:
        for key in LAYOUT_KEYS:
            set_setting(key, None)
        self.main_splitter.setSizes([SIDEBAR_WIDTH, max(600, self.width() - SIDEBAR_WIDTH)])
        self.right_splitter.setSizes([int(self.height() * 0.6), int(self.height() * 0.25)])
        self.log_dock.show()
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.log_dock)
        self.log_dock.setFloating(False)
        self.resizeDocks([self.log_dock], [110], Qt.Orientation.Vertical)

    # --- status and events ---

    def _event(self, message: str, level: str = "info", status_ms: int = 8000) -> None:
        """Record an event in the log and flash it in the status bar."""
        self.log.add(message, level)
        self.status_bar.showMessage(message, status_ms)

    def _update_status_bar(self) -> None:
        parts = []
        if self.state.connection_state == ConnectionState.CONNECTED:
            parts.append(f"Connected: {self.state.current_device_address or '?'}")
        else:
            parts.append("Disconnected")
        if self.recorder.active:
            battery = self._recording_battery()
            parts.append(f"Recording: {battery.label}" if battery else "Recording (no battery)")
        self.status_bar.showMessage(" | ".join(parts))

    def _recording_battery(self):
        if not self.recorder.active or not self.recorder.session_id:
            return None
        session = db.get_discharge_session(self.conn, self.recorder.session_id)
        if session is None or not session.battery_id:
            return None
        return db.get_battery_by_id(self.conn, session.battery_id)

    # --- session tracking ---

    def _handle_session_event(self, event) -> None:
        """React to a session starting, resuming, or ending."""
        if isinstance(event, SessionStarted):
            self.history_panel.clear_selections()
            self.plot_widget.clear_overlays()
            battery = self._recording_battery()
            where = f" for {battery.label}" if battery else " (no battery)"
            if event.resumed:
                self.sample_buffer.load_rows(db.get_discharge_data(self.conn, event.session_id))
                self._event(f"Resumed recording the running discharge{where}", "success")
            else:
                self.sample_buffer.clear()
                self.status_panel.clear()
                self._event(f"Discharge started — recording{where}", "success")
            self._refresh_reference()
            self._set_run_target(event.session_id)
            self.history_panel.refresh()
            self._update_status_bar()
            self._tray_recording(True)
        elif isinstance(event, SessionEnded):
            session = event.session
            reason = END_REASON_LABELS.get(session.end_reason or "", session.end_reason or "")
            ah = (session.delivered_mAh or 0) / 1000
            level = "success" if is_full_test(session) else "warning"
            self._update_status_bar()
            self._event(f"Run ended: {reason} — {ah:.3f} Ah in {duration(session.duration_s)}",
                        level, 15000)
            self.history_panel.refresh()
            self.battery_panel.refresh()
            self._refresh_health_dialog()
            self._invalidate_reference()
            self._sync_next_run_battery()
            self._tray_recording(False)
            # Only runs the device finished get a summary; host-side aborts don't.
            if session.status == "completed":
                self._notify_finished(session)
                self._show_summary(session)

    def _set_run_target(self, session_id: str) -> None:
        """Give the status panel what this run should deliver, for the ETA."""
        session = db.get_discharge_session(self.conn, session_id)
        if session is None:
            return
        expected, source = None, ""
        battery = db.get_battery_by_id(self.conn, session.battery_id) if session.battery_id else None
        if battery is not None:
            cond = health.conditions_of(session)
            previous = next(
                (t for t in reversed(db.list_full_tests(self.conn, battery.id))
                 if t.id != session.id and health.conditions_of(t) == cond),
                None,
            )
            if previous is not None:
                expected = previous.delivered_mAh / 1000
                source = f"last test at these settings ({local_datetime(previous.started_at, '%Y-%m-%d')})"
        if expected is None and session.current_A and session.cutoff_V:
            curve = self._reference_for(session.current_A, session.cutoff_V)
            if curve is not None:
                expected = curve.expected_Ah
                source = f"reference curve, {curve.description}"
        self.status_panel.set_target(expected, source, session.timeout_s)

    # --- reference curve ---

    def _reference_for(self, current_A: float, cutoff_V: float) -> reference.ReferenceCurve | None:
        key = (round(current_A, 1), round(cutoff_V, 1))
        if key not in self._reference_cache:
            try:
                self._reference_cache[key] = reference.reference_curve(self.conn, *key)
            except Exception as e:  # a bad curve must never break recording
                logging.getLogger("bd380").warning("Reference curve failed: %s", e)
                self._reference_cache[key] = None
        return self._reference_cache[key]

    def _refresh_reference(self) -> None:
        """Reference for the run being recorded, or for the Run panel's settings."""
        current, cutoff = None, None
        if self.recorder.active and self.recorder.session_id:
            session = db.get_discharge_session(self.conn, self.recorder.session_id)
            if session is not None:
                current, cutoff = session.current_A, session.cutoff_V
        if current is None or cutoff is None:
            settings = self.control_panel.get_settings()
            current, cutoff = settings.current_A, settings.cutoff_V
        self.plot_widget.set_reference(self._reference_for(current, cutoff))

    def _invalidate_reference(self) -> None:
        """Recorded runs changed: rebuild the reference from the new data."""
        self._reference_cache.clear()
        self._refresh_reference()

    def _open_session_dialog(self, session: DischargeSession, *, finished: bool) -> None:
        battery = db.get_battery_by_id(self.conn, session.battery_id) if session.battery_id else None
        previous = None
        if session.battery_id:
            previous = db.get_previous_full_test(
                self.conn, session.battery_id, before=session.started_at, exclude_id=session.id
            )
        dialog = SessionSummaryDialog(self.conn, session, battery, previous, self, finished=finished)
        dialog.notes_saved.connect(lambda _id: (self.history_panel.refresh(),
                                                self._refresh_health_dialog()))
        dialog.show()
        dialog.raise_()

    def _show_summary(self, session: DischargeSession) -> None:
        self._open_session_dialog(session, finished=True)

    def _show_details(self, session_id: str) -> None:
        session = db.get_discharge_session(self.conn, session_id)
        if session is not None:
            self._open_session_dialog(session, finished=False)

    def _on_sessions_changed(self) -> None:
        """A run was reassigned or deleted from the history list."""
        self.battery_panel.refresh()
        self._refresh_health_dialog()
        self._invalidate_reference()

    # --- dialogs ---

    def _show_health(self) -> None:
        if self._health_dialog is None:
            self._health_dialog = BatteryHealthDialog(
                self.conn, self.battery_panel.selected_battery_id, self
            )
            self._health_dialog.details_requested.connect(self._show_details)
            self._health_dialog.log_changed.connect(self.battery_panel.refresh)
            self._health_dialog.destroyed.connect(lambda: setattr(self, "_health_dialog", None))
            self._health_dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        else:
            self._health_dialog.refresh(self.battery_panel.selected_battery_id)
        self._health_dialog.show()
        self._health_dialog.raise_()
        self._health_dialog.activateWindow()

    def _refresh_health_dialog(self) -> None:
        if self._health_dialog is not None:
            self._health_dialog.refresh(self._health_dialog._selected_id())

    def _show_comparison(self) -> None:
        ComparisonDialog(self).exec()
        self.history_panel.refresh()
        self.battery_panel.refresh()
        self._invalidate_reference()

    # --- notifications ---

    def _setup_tray(self) -> None:
        """Menu-bar/tray icon, shown while recording; used for the finished notification."""
        self._tray: QSystemTrayIcon | None = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray = QSystemTrayIcon(app_icon(), self)
            self._tray.activated.connect(lambda _reason: self._bring_to_front())
            self._tray.messageClicked.connect(self._bring_to_front)
        self._tray_hide_timer = QTimer(self)
        self._tray_hide_timer.setSingleShot(True)
        self._tray_hide_timer.timeout.connect(lambda: self._tray and self._tray.hide())

    def _tray_recording(self, recording: bool) -> None:
        if self._tray is None:
            return
        if recording:
            battery = self._recording_battery()
            self._tray.setToolTip(f"BD380 Logger — recording {battery.label if battery else ''}".strip())
            self._tray_hide_timer.stop()
            self._tray.show()
        else:
            self._tray.setToolTip("BD380 Logger")
            # Keep it a little longer so the notification can still be clicked.
            self._tray_hide_timer.start(60_000)

    def _notify_finished(self, session: DischargeSession) -> None:
        battery = db.get_battery_by_id(self.conn, session.battery_id) if session.battery_id else None
        title = f"Discharge finished — {battery.label}" if battery else "Discharge finished"
        reason = END_REASON_LABELS.get(session.end_reason or "", session.end_reason or "")
        body = f"{reason}: {(session.delivered_mAh or 0) / 1000:.2f} Ah in {duration(session.duration_s)}"
        if session.final_mOhm:
            body += f", {session.final_mOhm} mΩ"
        if self._tray is not None:
            self._tray.show()
            self._tray.showMessage(title, body, app_icon(), 15_000)
        QApplication.alert(self)

    def _bring_to_front(self) -> None:
        self.showNormal() if self.isMinimized() else self.show()
        self.raise_()
        self.activateWindow()

    # --- actions ---

    def _do_scan(self) -> None:
        if self.state.connection_state == ConnectionState.DISCONNECTED:
            asyncio.create_task(self.ble_worker.scan_devices(timeout=5.0))

    def _do_connect(self) -> None:
        address = self.device_panel.selected_device_address
        name = self.device_panel.selected_device_name
        if not address or self.state.connection_state != ConnectionState.DISCONNECTED:
            return
        self.state.current_device_address = address
        self.recorder.device_address = address
        self.state.connection_state = ConnectionState.CONNECTING
        self.log.add(f"Connecting to {name or address}…")
        if not self._sim:
            save_last_device(address, name or "BD380")
        asyncio.create_task(self._connect_sequence(address))

    async def _connect_sequence(self, address: str) -> None:
        if await self.ble_worker.connect(address):
            await self.ble_worker.start_polling(interval=1.0)

    def _do_disconnect(self) -> None:
        if self.recorder.active:
            answer = QMessageBox.question(
                self,
                "Disconnect",
                "A run is being recorded. Disconnecting ends the recording here, "
                "but the BD380 keeps discharging.\n\nDisconnect anyway?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._handle_session_event(self.recorder.abort(DISCONNECTED))
        self.state.connection_state = ConnectionState.DISCONNECTING
        asyncio.create_task(self.ble_worker.disconnect())

    def _do_start_discharge(self) -> None:
        battery = self.battery_panel.selected_battery
        if battery is None:
            answer = QMessageBox.question(
                self,
                "No Battery Selected",
                "No battery is selected, so this run won't count toward any battery's health.\n\n"
                "You can assign it later: select “Unassigned runs”, then right-click the run.\n\n"
                "Start anyway?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        settings = self.control_panel.get_settings()
        self.recorder.timeout_s = settings.timeout_s
        self.recorder.battery_id = battery.id if battery else None
        self.recorder.request_start()
        self.log.add(
            f"Starting discharge: {settings.current_A:g} A to {settings.cutoff_V:.1f} V, "
            f"timeout {duration(settings.timeout_s)}"
        )
        asyncio.create_task(
            self.ble_worker.start_discharge(settings.current_A, settings.cutoff_V, settings.timeout_s)
        )

    def _do_stop_discharge(self) -> None:
        self.recorder.request_stop()
        self.log.add("Stopping discharge…")
        asyncio.create_task(self.ble_worker.stop_discharge())

    # --- BLE signal handlers ---

    def _on_scan_started(self) -> None:
        self.device_panel.set_scanning(True)
        self.status_bar.showMessage("Scanning…")

    def _on_scan_complete(self, devices: list) -> None:
        self.device_panel.set_scanning(False)
        self.device_panel.update_devices(devices)
        level = "info" if devices else "warning"
        self._event(f"Scan found {len(devices)} device(s)", level)

    def _on_connecting(self) -> None:
        self.state.connection_state = ConnectionState.CONNECTING

    def _on_connected(self) -> None:
        self.state.connection_state = ConnectionState.CONNECTED
        prevent_sleep()
        self.log.add(f"Connected to {self.state.current_device_address}", "success")
        self._update_status_bar()

    def _on_disconnected(self) -> None:
        allow_sleep()
        self._handle_session_event(self.recorder.abort(DISCONNECTED))
        self.state.connection_state = ConnectionState.DISCONNECTED
        self.state.current_device_address = None
        self.status_panel.clear()
        self.log.add("Disconnected")
        self._update_status_bar()

    def _on_connect_failed(self) -> None:
        """A connect or reconnect attempt failed. Any open session stays open."""
        self.state.connection_state = ConnectionState.DISCONNECTED
        self.log.add("Connection attempt failed", "warning")
        self._update_status_bar()

    def _on_connection_lost(self) -> None:
        """Unexpected link loss: keep the session open and try to get it back."""
        self.recorder.on_link_lost()
        self.state.connection_state = ConnectionState.DISCONNECTED
        recording = " (the run is still recorded once reconnected)" if self.recorder.active else ""
        self._event(f"Connection lost{recording}", "error")

        last_addr = self.ble_worker.last_address
        if not last_addr:
            return
        if self.device_panel.auto_reconnect_enabled:
            self._start_auto_reconnect()
        else:
            self._prompt_manual_reconnect(last_addr)

    def _start_auto_reconnect(self) -> None:
        self._reconnect_attempts = 0
        self._max_reconnect_attempts = 10
        self._reconnect_delay = 2.0
        self._do_auto_reconnect_attempt()

    def _do_auto_reconnect_attempt(self) -> None:
        self._reconnect_attempts += 1
        self._event(
            f"Reconnecting… (attempt {self._reconnect_attempts}/{self._max_reconnect_attempts})",
            status_ms=0,
        )
        asyncio.create_task(self._auto_reconnect_sequence())

    async def _auto_reconnect_sequence(self) -> None:
        if await self.ble_worker.reconnect():
            await self.ble_worker.start_polling(interval=1.0)
            self._event("Reconnected", "success", 3000)
        elif self._reconnect_attempts < self._max_reconnect_attempts:
            await asyncio.sleep(self._reconnect_delay)
            if (self.state.connection_state == ConnectionState.DISCONNECTED
                    and self.device_panel.auto_reconnect_enabled):
                self._do_auto_reconnect_attempt()
        else:
            self._event("Gave up reconnecting", "error")
            self._prompt_manual_reconnect(self.ble_worker.last_address)

    def _prompt_manual_reconnect(self, address: str) -> None:
        reply = QMessageBox.question(
            self,
            "Connection Lost",
            f"Lost connection to {address}.\n\nReconnect?\n"
            "(If the BD380 is still discharging, recording picks up where it left off.)",
        )
        if reply == QMessageBox.StandardButton.Yes:
            asyncio.create_task(self._reconnect_and_resume())

    async def _reconnect_and_resume(self) -> None:
        if await self.ble_worker.reconnect():
            await self.ble_worker.start_polling(interval=1.0)

    def _on_sample(self, sample: Sample) -> None:
        self.state.update_sample(sample)
        try:
            self._handle_session_event(self.recorder.on_sample(sample))
        except Exception as e:
            self._on_error(f"Failed to save data: {e}")
        self.sample_buffer.append(sample)
        self.status_panel.update_sample(sample)
        self.plot_widget.update_data(self.sample_buffer)

    def _on_error(self, message: str) -> None:
        self._event(f"Error: {message}", "error")
        if not self.log_dock.isVisible():
            self.log_dock.show()

    def _on_connection_state_changed(self, state: ConnectionState) -> None:
        self.device_panel.set_connection_state(state)
        self.control_panel.set_connection_state(state)
        self.connect_action.setText("Disconnect" if state == ConnectionState.CONNECTED else "Connect")
        self.scan_action.setEnabled(state == ConnectionState.DISCONNECTED)
        self._update_status_bar()

    def _on_device_state_changed(self, state) -> None:
        self.control_panel.set_device_state(state)

    def _on_battery_log_changed(self, message: str) -> None:
        """A Beak reading was recorded from the battery panel."""
        self._event(message, "success")
        self._refresh_health_dialog()

    def _on_battery_changed(self, battery) -> None:
        # Show the battery's latest run on the plot, unless a run is being recorded.
        self.history_panel.set_battery(battery, show_latest=not self.recorder.active)
        for action in (self.edit_battery_action, self.beak_action):
            action.setEnabled(battery is not None)
        set_setting("last_battery_id", battery.id if battery else None)
        self._sync_next_run_battery()

    def _sync_next_run_battery(self) -> None:
        """The next run records against the selected battery (not changed mid-run)."""
        if self.recorder.active:
            return
        battery = self.battery_panel.selected_battery
        self.recorder.battery_id = battery.id if battery else None
        self.control_panel.set_battery_label(battery.label if battery else None)

    # --- overlays ---

    def _on_overlay_changed(self, session_ids: list[str]) -> None:
        if not session_ids:
            self.plot_widget.clear_overlays()
            return
        self.plot_widget.set_overlays(self._load_overlay_data(session_ids))

    def _load_overlay_data(self, session_ids: list[str]) -> list[OverlaySession]:
        """Load stored runs for overlaying on the live plot."""
        overlays = []
        try:
            for i, session_id in enumerate(session_ids[:4]):
                session = db.get_discharge_session(self.conn, session_id)
                data = db.get_discharge_data(self.conn, session_id)
                if not session or not data:
                    continue
                battery = db.get_battery_by_id(self.conn, session.battery_id) if session.battery_id else None
                name = battery.label if battery else "Unassigned"
                label = f"{name} ({local_datetime(session.started_at, '%Y-%m-%d')})"

                def column(key: str, scale: float = 1.0) -> np.ndarray:
                    return np.array([d[key] * scale for d in data], dtype=np.float64)

                voltages = column("voltage_mV", 0.001)
                currents = column("current_mA", 0.001)
                overlays.append(OverlaySession(
                    session_id=session_id,
                    label=label,
                    color=OVERLAY_COLORS[i % len(OVERLAY_COLORS)],
                    times=column("elapsed_s"),
                    voltages=voltages,
                    currents=currents,
                    capacities=column("capacity_mAh", 0.001),
                    energies=column("energy_mWh", 0.001),
                    powers=voltages * currents,
                ))
        except Exception as e:
            self._on_error(f"Failed to load overlay: {e}")
        return overlays

    # --- shutdown ---

    def closeEvent(self, event) -> None:
        if self.recorder.active:
            answer = QMessageBox.question(
                self,
                "Quit",
                "A run is being recorded. The BD380 keeps discharging after you quit, and "
                "recording resumes if you reopen the app before it finishes.\n\nQuit anyway?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._exit_full_screen_graphs()  # so the saved layout isn't the stripped-down one
        self._save_layout()
        for name in ("bleak", "bd380"):
            logging.getLogger(name).removeHandler(self._log_handler)
        try:
            # Ends the session; it's resumed if the device is still running on next launch.
            self.recorder.close(abort_reason=APP_CLOSED)
            self.conn.close()
        except Exception:
            pass
        if self.ble_worker.is_connected:
            asyncio.create_task(self.ble_worker.disconnect())
        allow_sleep()
        event.accept()
