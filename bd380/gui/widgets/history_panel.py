"""Session history for the selected battery: a table of runs with overlay checkboxes."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from bd380 import db
from bd380.models import Battery, DischargeSession

from ..formatting import duration, end_reason, is_full_test, local_datetime, session_tooltip

ACTIVE_COLOR = "#e74c3c"
PARTIAL_COLOR = "#888888"


def style_session_item(item: QListWidgetItem | QTableWidgetItem, session: DischargeSession) -> None:
    """Tooltip with details; red for the run being recorded, grey for runs that didn't reach cutoff."""
    item.setToolTip(session_tooltip(session))
    if session.status == "active":
        item.setForeground(QColor(ACTIVE_COLOR))
    elif not is_full_test(session):
        item.setForeground(QColor(PARTIAL_COLOR))


COLUMNS = ["Date", "Ah", "Wh", "Duration", "mΩ", "Result", "Notes"]


class SortableItem(QTableWidgetItem):
    """Sorts by the numeric value stored in UserRole, not the display text."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        a = self.data(Qt.ItemDataRole.UserRole + 1)
        b = other.data(Qt.ItemDataRole.UserRole + 1)
        if a is None or b is None:
            return (a is None) and (b is not None)
        return a < b


class HistoryPanel(QGroupBox):
    """Runs for the selected battery (or unassigned runs when none is selected)."""

    overlay_changed = Signal(list)  # session ids to overlay on the plot
    details_requested = Signal(str)  # session id
    sessions_changed = Signal()  # a run was reassigned or deleted

    MAX_OVERLAYS = 4

    def __init__(
        self,
        conn: sqlite3.Connection,
        batteries: Callable[[], list[Battery]],
        active_session: Callable[[], str | None],
    ) -> None:
        super().__init__("History")
        self._conn = conn
        self._batteries = batteries
        self._active_session = active_session
        self._battery: Battery | None = None
        self._sessions: list[DischargeSession] = []
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header = self.table.horizontalHeader()
        for col in range(len(COLUMNS) - 1):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)
        header.setSortIndicator(0, Qt.SortOrder.DescendingOrder)  # newest first
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        self.table.customContextMenuRequested.connect(self._show_menu)
        layout.addWidget(self.table)

        row = QHBoxLayout()
        self.hint = QLabel("Tick runs to overlay them · double-click for details · right-click for more")
        self.hint.setStyleSheet(f"color: {PARTIAL_COLOR};")
        self.clear_btn = QPushButton("Clear Overlays")
        self.clear_btn.clicked.connect(self.clear_selections)
        row.addWidget(self.hint)
        row.addStretch()
        row.addWidget(self.clear_btn)
        layout.addLayout(row)

    # --- loading ---

    def set_battery(self, battery: Battery | None, *, show_latest: bool = False) -> None:
        """Show a battery's runs (None: unassigned runs).

        With ``show_latest``, the newest run that has recorded data is ticked
        (so it's plotted) and highlighted.
        """
        self._battery = battery
        self.setTitle(f"History — {battery.label}" if battery else "History — unassigned runs")
        self._load()
        self._populate(set())
        latest = self._latest_with_data() if show_latest else None
        if latest is not None:
            self._check_and_select(latest.id)
        self.overlay_changed.emit([latest.id] if latest else [])

    def refresh(self) -> None:
        """Reload runs from the database, keeping overlay ticks where possible."""
        checked = set(self.checked_session_ids())
        self._load()
        self._populate(checked)

    def _load(self) -> None:
        try:
            if self._battery is not None:
                self._sessions = db.list_sessions_for_battery(self._conn, self._battery.id)
            else:
                self._sessions = db.list_unassigned_sessions(self._conn)
        except Exception:
            self._sessions = []

    def _latest_with_data(self) -> DischargeSession | None:
        """Newest finished run that has samples to plot (sessions are newest first)."""
        for s in self._sessions:
            if s.status != "active" and db.get_discharge_data_count(self._conn, s.id) > 0:
                return s
        return None

    def _check_and_select(self, session_id: str) -> None:
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == session_id:
                self.table.blockSignals(True)
                item.setCheckState(Qt.CheckState.Checked)
                self.table.blockSignals(False)
                self.table.selectRow(r)
                self.table.scrollToItem(item)
                return

    def _populate(self, checked: set[str]) -> None:
        table = self.table
        table.blockSignals(True)
        table.setSortingEnabled(False)
        table.setRowCount(len(self._sessions))
        for r, s in enumerate(self._sessions):
            ah = s.delivered_mAh / 1000 if s.delivered_mAh is not None else None
            wh = s.delivered_mWh / 1000 if s.delivered_mWh is not None else None
            cells = [
                (local_datetime(s.started_at), s.started_at),
                (f"{ah:.3f}" if ah is not None else "–", ah),
                (f"{wh:.1f}" if wh is not None else "–", wh),
                (duration(s.duration_s) if s.duration_s else "–", s.duration_s),
                (str(s.final_mOhm) if s.final_mOhm else "–", s.final_mOhm),
                (end_reason(s), end_reason(s)),
                ((s.notes or "").replace("\n", " "), s.notes or ""),
            ]
            for c, (text, key) in enumerate(cells):
                item = SortableItem(text)
                item.setData(Qt.ItemDataRole.UserRole, s.id)
                item.setData(Qt.ItemDataRole.UserRole + 1, key)
                if c in (1, 2, 3, 4):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                style_session_item(item, s)
                if c == 0:
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(
                        Qt.CheckState.Checked if s.id in checked else Qt.CheckState.Unchecked
                    )
                table.setItem(r, c, item)
        table.setSortingEnabled(True)  # re-applies the header's current sort
        table.blockSignals(False)
        still_checked = self.checked_session_ids()
        if set(still_checked) != checked:
            self.overlay_changed.emit(still_checked)

    # --- overlays ---

    def checked_session_ids(self) -> list[str]:
        ids = []
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                ids.append(item.data(Qt.ItemDataRole.UserRole))
        return ids

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        selected = self.checked_session_ids()
        if len(selected) > self.MAX_OVERLAYS:
            self.table.blockSignals(True)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.table.blockSignals(False)
            return
        self.overlay_changed.emit(selected)

    def clear_selections(self) -> None:
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item is not None:
                item.setCheckState(Qt.CheckState.Unchecked)
        self.table.blockSignals(False)
        self.overlay_changed.emit([])

    # --- actions ---

    def _session_at(self, row: int) -> DischargeSession | None:
        item = self.table.item(row, 0)
        if item is None:
            return None
        sid = item.data(Qt.ItemDataRole.UserRole)
        return next((s for s in self._sessions if s.id == sid), None)

    def _on_double_click(self, row: int, _col: int) -> None:
        session = self._session_at(row)
        if session is not None:
            self.details_requested.emit(session.id)

    def _show_menu(self, pos: QPoint) -> None:
        row = self.table.rowAt(pos.y())
        session = self._session_at(row) if row >= 0 else None
        if session is None:
            return
        recording = session.id == self._active_session()
        menu = QMenu(self)
        menu.addAction("Details && Notes…", lambda: self.details_requested.emit(session.id))

        assign = menu.addMenu("Assign to Battery")
        for battery in self._batteries():
            action = assign.addAction(battery.label, lambda b=battery: self._assign(session, b))
            action.setEnabled(battery.id != session.battery_id)
        if session.battery_id is not None:
            assign.addSeparator()
            assign.addAction("Unassign", lambda: self._assign(session, None))
        assign.setEnabled(not recording)

        menu.addSeparator()
        delete = menu.addAction("Delete Run…", lambda: self._delete(session))
        delete.setEnabled(not recording)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _assign(self, session: DischargeSession, battery: Battery | None) -> None:
        db.update_session_battery(self._conn, session.id, battery.id if battery else None)
        self._conn.commit()
        self.refresh()
        self.sessions_changed.emit()

    def _delete(self, session: DischargeSession) -> None:
        answer = QMessageBox.question(
            self,
            "Delete Run",
            f"Delete the run from {local_datetime(session.started_at)} and all its data?\n\n"
            "This can't be undone.",
            QMessageBox.StandardButton.Delete | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Delete:
            return
        db.delete_discharge_session(self._conn, session.id)
        self._conn.commit()
        self.refresh()
        self.sessions_changed.emit()
