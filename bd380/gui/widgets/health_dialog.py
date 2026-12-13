"""Battery health: a table of all batteries plus capacity/resistance trends for one."""

from __future__ import annotations

import sqlite3

import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from bd380 import db, health
from bd380.health import BatteryHealth

from .. import plot_theme
from ..formatting import (
    RATING_COLORS,
    beak_text,
    duration,
    local_datetime,
    percent,
    sag_text,
)
from .history_panel import SortableItem

SUMMARY_COLUMNS = [
    "Battery", "Rating", "vs Ref", "Std Ah", "Sag", "Tests", "Latest Ah", "Change",
    "mΩ", "ΔmΩ", "Beak mΩ", "Last test",
]
TEST_COLUMNS = ["#", "Date", "Settings", "Start V", "Ah", "vs Ref", "mΩ", "Duration"]
LOG_COLUMNS = ["Date", "Reading", "Notes"]
BEAK_COLOR = "#9b59b6"


def _item(text: str, key=None, *, align_right: bool = False, color: str | None = None):
    item = SortableItem(text)
    item.setData(Qt.ItemDataRole.UserRole + 1, key if key is not None else text)
    if align_right:
        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    if color:
        item.setForeground(QColor(color))
    return item


def _setup_table(table: QTableWidget, columns: list[str]) -> None:
    table.setHorizontalHeaderLabels(columns)
    table.verticalHeader().hide()
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)


class BatteryHealthDialog(QDialog):
    """Non-modal overview of every battery's health."""

    details_requested = Signal(str)  # session id
    log_changed = Signal()  # a Beak reading was deleted

    def __init__(self, conn: sqlite3.Connection, select_id: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self._conn = conn
        self._rows: list[BatteryHealth] = []
        self._beaks: dict = {}
        self.setWindowTitle("Battery Health")
        self.resize(1000, 700)
        self._setup_ui()
        self.refresh(select_id)

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        explain = QLabel()
        explain.setWordWrap(True)
        explain.setTextFormat(Qt.TextFormat.RichText)
        self.explain = explain
        self.retired_check = QCheckBox("Include retired")
        self.retired_check.toggled.connect(lambda _on: self.refresh(self._selected_id()))
        top.addWidget(explain, 1)
        top.addWidget(self.retired_check)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(splitter)

        self.summary = QTableWidget(0, len(SUMMARY_COLUMNS))
        _setup_table(self.summary, SUMMARY_COLUMNS)
        self.summary.setSortingEnabled(True)
        self.summary.horizontalHeader().setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        self.summary.itemSelectionChanged.connect(self._on_battery_selected)
        splitter.addWidget(self.summary)

        detail = QWidget()
        detail_layout = QHBoxLayout(detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        splitter.addWidget(detail)

        plots = pg.GraphicsLayoutWidget()
        plot_theme.register(plots)
        self.ah_plot = plots.addPlot(row=0, col=0)
        self.ah_plot.setLabel("left", "Capacity vs reference (%)")
        self.ah_plot.showGrid(x=True, y=True, alpha=0.3)
        self.r_plot = plots.addPlot(row=1, col=0)
        self.r_plot.setLabel("left", "Internal resistance", units="Ω")
        self.r_plot.setLabel("bottom", "Full test #")
        self.r_plot.showGrid(x=True, y=True, alpha=0.3)
        self.r_plot.setXLink(self.ah_plot)
        # Beak readings get their own chart: the Beak reads far lower than the BD380's
        # end-of-test resistance, so on one axis its trend would flatten out. Only shown
        # for batteries that have readings.
        self._plots = plots
        self.beak_plot = pg.PlotItem()
        self.beak_plot.setLabel("left", "Beak resistance", units="Ω")
        self.beak_plot.setLabel("bottom", "Full test #")
        self.beak_plot.showGrid(x=True, y=True, alpha=0.3)
        self.beak_plot.setXLink(self.ah_plot)
        detail_layout.addWidget(plots, 4)

        right = QVBoxLayout()
        self.verdict = QLabel()
        self.verdict.setWordWrap(True)
        self.verdict.setTextFormat(Qt.TextFormat.RichText)
        right.addWidget(self.verdict)
        tabs = QTabWidget()
        right.addWidget(tabs)

        tests_page = QWidget()
        tests_layout = QVBoxLayout(tests_page)
        tests_layout.setContentsMargins(0, 0, 0, 0)
        self.tests = QTableWidget(0, len(TEST_COLUMNS))
        _setup_table(self.tests, TEST_COLUMNS)
        self.tests.cellDoubleClicked.connect(self._on_test_double_click)
        tests_layout.addWidget(self.tests)
        hint = QLabel("Double-click a test, or click a point, for details and notes.")
        hint.setStyleSheet("color: #888;")
        tests_layout.addWidget(hint)
        tabs.addTab(tests_page, "Full tests")

        log_page = QWidget()
        log_layout = QVBoxLayout(log_page)
        log_layout.setContentsMargins(0, 0, 0, 0)
        self.log_table = QTableWidget(0, len(LOG_COLUMNS))
        _setup_table(self.log_table, LOG_COLUMNS)
        self.log_table.itemSelectionChanged.connect(
            lambda: self.delete_btn.setEnabled(bool(self.log_table.selectedItems()))
        )
        log_layout.addWidget(self.log_table)
        log_buttons = QHBoxLayout()
        log_buttons.addStretch()
        self.delete_btn = QPushButton("Delete Entry")
        self.delete_btn.setToolTip("Remove a Beak reading entered by mistake")
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self._delete_log_entry)
        log_buttons.addWidget(self.delete_btn)
        log_layout.addLayout(log_buttons)
        self.log_tab_index = tabs.addTab(log_page, "Beak Readings")
        self.tabs = tabs

        detail_layout.addLayout(right, 3)

        splitter.setSizes([220, 460])

    # --- data ---

    def refresh(self, select_id: str | None = None) -> None:
        self._rows = health.all_battery_health(
            self._conn, include_retired=self.retired_check.isChecked()
        )
        self._beaks = db.latest_beak_readings(self._conn)
        self._update_explanation()
        table = self.summary
        table.blockSignals(True)
        table.setSortingEnabled(False)
        table.setRowCount(len(self._rows))
        for r, h in enumerate(self._rows):
            rating, reasons = h.assess()
            bat = h.battery
            label = bat.label + (" (retired)" if bat.is_retired else "")
            rating_text = health.RATING_LABELS[rating] + (" ⚠" if h.warnings else "")
            std_ah, sag = h.standard_Ah, h.sag_V
            beak = self._beaks.get(bat.id)
            beak_r = beak.resistance_mOhm if beak else None
            cells = [
                _item(label, bat.label.lower()),
                _item(rating_text, list(health.RATING_LABELS).index(rating),
                      color=RATING_COLORS[rating]),
                _item(percent(h.pct_of_reference), h.pct_of_reference, align_right=True),
                _item(f"{std_ah:.1f}" if std_ah is not None else "–", std_ah, align_right=True),
                _item(sag_text(sag), sag, align_right=True,
                      color=RATING_COLORS["retire"] if sag is not None
                      and sag > health.SAG_LIMIT_V else None),
                _item(str(len(h.tests)), len(h.tests), align_right=True),
                _item(f"{h.latest_Ah:.2f}" if h.latest_Ah is not None else "–", h.latest_Ah,
                      align_right=True),
                _item(percent(h.change_pct, signed=True), h.change_pct, align_right=True),
                _item(str(h.latest_mOhm) if h.latest_mOhm else "–", h.latest_mOhm,
                      align_right=True),
                _item(percent(h.r_change_pct, signed=True), h.r_change_pct, align_right=True),
                _item(f"{beak_r:g}" if beak_r is not None else "–", beak_r, align_right=True),
                _item(local_datetime(h.last_tested, "%Y-%m-%d") if h.last_tested else "–",
                      h.last_tested or ""),
            ]
            for c, item in enumerate(cells):
                item.setData(Qt.ItemDataRole.UserRole, bat.id)
                item.setToolTip("\n".join(reasons) if reasons else "No concerns")
                table.setItem(r, c, item)
        table.setSortingEnabled(True)
        table.blockSignals(False)

        row = 0
        for r in range(table.rowCount()):
            if table.item(r, 0).data(Qt.ItemDataRole.UserRole) == select_id:
                row = r
                break
        if table.rowCount():
            table.selectRow(row)
        self._on_battery_selected()

    def _update_explanation(self) -> None:
        refs = self._rows[0].refs if self._rows else None
        standard = refs.standard if refs else None
        if standard is not None:
            head = (f"Standard test {health.describe(standard.conditions)}: a typical healthy "
                    f"battery delivers <b>{standard.expected_Ah:.1f} Ah</b> "
                    f"({standard.description}).")
        else:
            head = ("No reference for the standard test yet: it needs full tests from at least "
                    f"{health.MIN_FLEET} batteries at the same settings.")
        self.explain.setText(
            f"{head}<br><span style='color:#888'>Each battery's latest full test is compared with "
            f"the reference curve for its settings (<i>vs Ref</i>; <i>Std Ah</i> is the same "
            f"result on the standard test). Match from {health.MATCH_PCT:.0f}%, practice from "
            f"{health.RETIRE_PCT:.0f}%, retire below. Voltage sagging more than "
            f"{health.SAG_LIMIT_V * 1000:.0f} mV below the reference under load "
            f"(<i>Sag</i>, at {health.reference.STANDARD_CURRENT_A:g} A) means practice only. "
            f"⚠ = resistance up {health.R_RISE_WARN_PCT:.0f}% since the first test, or capacity "
            f"down {health.DROP_WARN_PCT:.0f}% since the last one.</span>"
        )

    def _selected_id(self) -> str | None:
        items = self.summary.selectedItems()
        return items[0].data(Qt.ItemDataRole.UserRole) if items else None

    def _selected(self) -> BatteryHealth | None:
        bid = self._selected_id()
        return next((h for h in self._rows if h.battery.id == bid), None)

    def _on_battery_selected(self) -> None:
        h = self._selected()
        self.ah_plot.clear()
        self.r_plot.clear()
        self.beak_plot.clear()
        self.tests.setRowCount(0)
        self.log_table.setRowCount(0)
        if h is None:
            self.verdict.setText("Add a battery and run a full discharge to see its health.")
            return

        rating, reasons = h.assess()
        color = RATING_COLORS[rating]
        label = health.RATING_LABELS[rating]
        text = f"<b>{h.battery.label}</b>: <span style='color:{color}'><b>{label}</b></span>"
        if reasons:
            text += "<ul style='margin:0'>" + "".join(f"<li>{r}</li>" for r in reasons) + "</ul>"
        self.verdict.setText(text)

        self._fill_tests(h)
        self._fill_log(h)
        self._plot(h)

    def _fill_tests(self, h: BatteryHealth) -> None:
        table = self.tests
        tests = list(reversed(h.tests))  # newest first
        table.setRowCount(len(tests))
        for r, t in enumerate(tests):
            pct = h.pct_for(t)
            start_v, full = h.start_V.get(t.id), h.started_full(t)
            cells = [
                _item(str(len(tests) - r), align_right=True),
                _item(local_datetime(t.started_at)),
                _item(health.describe(health.conditions_of(t)), align_right=True),
                _item(f"{start_v:.2f}" if start_v is not None else "–", align_right=True,
                      color=RATING_COLORS["practice"] if full is False else None),
                _item(f"{t.delivered_mAh / 1000:.3f}", align_right=True),
                _item(percent(pct), align_right=True,
                      color=RATING_COLORS[health.rating_for_pct(pct)] if pct is not None else None),
                _item(str(t.final_mOhm) if t.final_mOhm else "–", align_right=True),
                _item(duration(t.duration_s), align_right=True),
            ]
            for c, item in enumerate(cells):
                item.setData(Qt.ItemDataRole.UserRole, t.id)
                if t.notes:
                    item.setToolTip(t.notes)
                table.setItem(r, c, item)

    def _fill_log(self, h: BatteryHealth) -> None:
        """Beak readings for one battery, newest first."""
        readings = db.list_beak_readings(self._conn, h.battery.id)
        table = self.log_table
        table.setRowCount(len(readings))
        for r, b in enumerate(readings):
            cells = [_item(local_datetime(b.taken_at)), _item(beak_text(b)), _item(b.notes or "")]
            for c, item in enumerate(cells):
                item.setData(Qt.ItemDataRole.UserRole, b.id)
                table.setItem(r, c, item)
        self.tabs.setTabText(self.log_tab_index, f"Beak Readings ({len(readings)})")
        self.delete_btn.setEnabled(False)

    def _delete_log_entry(self) -> None:
        items = self.log_table.selectedItems()
        if not items:
            return
        reading_id = items[0].data(Qt.ItemDataRole.UserRole)
        when = self.log_table.item(items[0].row(), 0).text()
        if QMessageBox.question(self, "Delete Entry", f"Delete the Beak reading from {when}?") \
                != QMessageBox.StandardButton.Yes:
            return
        db.delete_beak_reading(self._conn, reading_id)
        self._conn.commit()
        self.refresh(self._selected_id())
        self.log_changed.emit()

    def _beak_points(self, h: BatteryHealth) -> list[tuple[float, float, str]]:
        """Beak resistance readings placed between the full tests they fall between.

        The x axis counts full tests, so a reading taken after test 3 and before
        test 4 sits between 3 and 4 (several readings in one gap are spread out).
        """
        readings = [b for b in reversed(db.list_beak_readings(self._conn, h.battery.id))
                    if b.resistance_mOhm is not None]
        gaps: dict[int, list] = {}
        for b in readings:
            n = sum(1 for t in h.tests if t.started_at < b.taken_at)
            gaps.setdefault(n, []).append(b)
        points = []
        for n, group in gaps.items():
            for i, b in enumerate(group):
                x = n + (i + 1) / (len(group) + 1)
                points.append((x, b.resistance_mOhm, local_datetime(b.taken_at)))
        return sorted(points)

    def _show_beak_plot(self, show: bool) -> None:
        shown = self.beak_plot in self._plots.ci.items
        if show and not shown:
            self._plots.addItem(self.beak_plot, row=2, col=0)
        elif not show and shown:
            self._plots.removeItem(self.beak_plot)
        self.r_plot.setLabel("bottom", "" if show else "Full test #")

    def _plot(self, h: BatteryHealth) -> None:
        """Capacity and resistance per full test, numbered 1… in order (oldest first)."""
        tests = h.tests
        beak = self._beak_points(h)
        if not tests and not beak:
            self._show_beak_plot(False)
            return
        xs = list(range(1, len(tests) + 1))
        dates = {t.id: local_datetime(t.started_at) for t in tests}

        # Each test against the reference for its own settings, so 10 A and 15 A tests
        # share one scale. Tests with no reference are left off this chart.
        rated = [(x, h.pct_for(t), t.id) for x, t in zip(xs, tests)]
        rated = [(x, pct, tid) for x, pct, tid in rated if pct is not None]
        for value, col, style, name in (
            (100.0, "#888888", Qt.PenStyle.DashLine, "reference"),
            (health.MATCH_PCT, RATING_COLORS[health.PRACTICE], Qt.PenStyle.DotLine, "match"),
            (health.RETIRE_PCT, RATING_COLORS[health.RETIRE], Qt.PenStyle.DashLine, "retire"),
        ):
            self.ah_plot.addItem(pg.InfiniteLine(
                value, angle=0, pen=pg.mkPen(col, style=style), label=name,
                labelOpts={"position": 0.02, "color": col, "anchors": [(0, 1), (0, 1)]},
            ))
        if rated:
            px, py, pid = (list(v) for v in zip(*rated))
            self.ah_plot.plot(px, py, pen=pg.mkPen("#3498db", width=2))
            self._scatter(self.ah_plot, px, py, pid, dates, "#3498db", "% of reference")
            self.ah_plot.setYRange(min(min(py), health.RETIRE_PCT) - 5, max(max(py), 100) + 5)

        r_points = [(x, t.final_mOhm, t.id) for x, t in zip(xs, tests) if t.final_mOhm]
        if r_points:
            rx, ry, rid = (list(v) for v in zip(*r_points))
            self.r_plot.plot(rx, [r / 1000 for r in ry], pen=pg.mkPen("#e67e22", width=2))
            self._scatter(self.r_plot, rx, [r / 1000 for r in ry], rid, dates, "#e67e22", "mΩ",
                          scale=1000)
        self._show_beak_plot(bool(beak))
        if beak:
            bx, by, bdates = (list(v) for v in zip(*beak))
            self.beak_plot.plot(bx, [r / 1000 for r in by], pen=pg.mkPen(BEAK_COLOR, width=1,
                                                                          style=Qt.PenStyle.DotLine))
            self.beak_plot.addItem(pg.ScatterPlotItem(
                bx, [r / 1000 for r in by], data=bdates, size=9, symbol="d",
                brush=pg.mkBrush(BEAK_COLOR), pen=pg.mkPen(plot_theme.colors()[0]),
                hoverable=True,
                tip=lambda x, y, data: f"Beak · {data}\n{y * 1000:.3g} mΩ",
            ))

        # Whole-number ticks only, with a little room either side.
        ticks = [[(x, str(x)) for x in xs]]
        for plot in (self.ah_plot, self.r_plot, self.beak_plot):
            plot.getAxis("bottom").setTicks(ticks)
        all_x = xs + [x for x, _, _ in beak]
        self.ah_plot.setXRange(min(all_x) - 0.5, max(all_x) + 0.5, padding=0)

    def _scatter(self, plot, xs, ys, ids, dates, color: str, unit: str, scale: float = 1.0) -> None:
        scatter = pg.ScatterPlotItem(
            xs, ys, data=ids, size=10, brush=pg.mkBrush(color),
            pen=pg.mkPen(plot_theme.colors()[0]), hoverable=True,
            tip=lambda x, y, data: f"Test {x:.0f} · {dates[data]}\n{y * scale:.3g} {unit}",
        )
        scatter.sigClicked.connect(self._on_point_clicked)
        plot.addItem(scatter)

    def _on_point_clicked(self, _item, spots, _ev=None) -> None:
        if len(spots):
            self.details_requested.emit(spots[0].data())

    def _on_test_double_click(self, row: int, _col: int) -> None:
        item = self.tests.item(row, 0)
        if item is not None:
            self.details_requested.emit(item.data(Qt.ItemDataRole.UserRole))

