"""Session history panel for viewing and overlaying past discharge sessions."""

from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from bd380 import db
from bd380.models import DischargeSession


class HistoryPanel(QGroupBox):
    """Panel displaying discharge session history for the selected battery."""

    # Emits list of session IDs when overlay selection changes
    overlay_changed = Signal(list)

    MAX_OVERLAYS = 4

    def __init__(self) -> None:
        super().__init__("Session History")
        self._battery_id: str | None = None
        self._sessions: list[DischargeSession] = []
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        # Session list with checkboxes
        self.session_list = QListWidget()
        self.session_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.session_list.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.session_list)

        # Clear button
        btn_row = QHBoxLayout()
        self.clear_btn = QPushButton("Clear Overlays")
        self.clear_btn.clicked.connect(self.clear_selections)
        btn_row.addWidget(self.clear_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

    def set_battery(self, battery) -> None:
        """Load sessions when battery changes.

        Args:
            battery: Battery object or None
        """
        if battery is None:
            self._battery_id = None
            self._sessions = []
            self.session_list.clear()
            self.overlay_changed.emit([])
            return

        self._battery_id = battery.id
        self._load_sessions()

    def _load_sessions(self) -> None:
        """Fetch sessions from database for current battery."""
        if not self._battery_id:
            return

        try:
            with db.connect() as conn:
                self._sessions = db.list_sessions_for_battery(conn, self._battery_id)
        except Exception:
            self._sessions = []

        self._populate_list()

    def _populate_list(self) -> None:
        """Populate the list widget with sessions."""
        self.session_list.blockSignals(True)
        self.session_list.clear()

        for session in self._sessions:
            # Format: "2024-03-15 14:30 | 1.234 Ah | 23m"
            date_str = "?"
            time_str = ""
            if session.started_at:
                try:
                    # Parse UTC timestamp and convert to local time
                    utc_dt = datetime.fromisoformat(session.started_at.replace("Z", "+00:00"))
                    if utc_dt.tzinfo is None:
                        utc_dt = utc_dt.replace(tzinfo=timezone.utc)
                    local_dt = utc_dt.astimezone()
                    date_str = local_dt.strftime("%Y-%m-%d")
                    time_str = local_dt.strftime("%H:%M")
                except ValueError:
                    date_str = session.started_at[:10]
                    if len(session.started_at) > 16:
                        time_str = session.started_at[11:16]

            # Capacity (convert mAh to Ah)
            capacity_str = ""
            if session.delivered_mAh:
                capacity_Ah = session.delivered_mAh / 1000.0
                capacity_str = f"{capacity_Ah:.3f} Ah"

            # Duration
            duration_str = ""
            if session.duration_s:
                mins = session.duration_s // 60
                if mins >= 60:
                    hours = mins // 60
                    mins = mins % 60
                    duration_str = f"{hours}h {mins}m"
                else:
                    duration_str = f"{mins}m"

            parts = [f"{date_str} {time_str}".strip()]
            if capacity_str:
                parts.append(capacity_str)
            if duration_str:
                parts.append(duration_str)

            display = " | ".join(parts)

            item = QListWidgetItem(display)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, session.id)
            self.session_list.addItem(item)

        self.session_list.blockSignals(False)

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        """Handle checkbox state change."""
        # Enforce max overlays limit
        selected = self._get_selected_session_ids()
        if len(selected) > self.MAX_OVERLAYS:
            # Uncheck the item that was just checked
            self.session_list.blockSignals(True)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.session_list.blockSignals(False)
            return

        self.overlay_changed.emit(selected)

    def _get_selected_session_ids(self) -> list[str]:
        """Get IDs of checked sessions."""
        selected = []
        for i in range(self.session_list.count()):
            item = self.session_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                session_id = item.data(Qt.ItemDataRole.UserRole)
                selected.append(session_id)
        return selected

    def clear_selections(self) -> None:
        """Uncheck all sessions."""
        self.session_list.blockSignals(True)
        for i in range(self.session_list.count()):
            item = self.session_list.item(i)
            item.setCheckState(Qt.CheckState.Unchecked)
        self.session_list.blockSignals(False)
        self.overlay_changed.emit([])

    def refresh(self) -> None:
        """Reload sessions from database."""
        self._load_sessions()
