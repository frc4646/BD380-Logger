"""Make pyqtgraph charts follow the app's light/dark appearance.

pyqtgraph has its own colors (black background by default) and reads them
when items are created. ``register`` themes a chart from the current Qt
palette now and again whenever the system switches between light and dark.
"""

from __future__ import annotations

import weakref

import pyqtgraph as pg
from PySide6.QtCore import QPointF, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

_charts: weakref.WeakSet[pg.GraphicsView] = weakref.WeakSet()
_watching = False


def colors() -> tuple[QColor, QColor]:
    """(background, foreground) from the current palette."""
    palette = QApplication.palette()
    return palette.color(QPalette.ColorRole.Base), palette.color(QPalette.ColorRole.Text)


def is_dark() -> bool:
    return colors()[0].lightness() < 128


def _set_defaults() -> None:
    background, foreground = colors()
    pg.setConfigOptions(background=background, foreground=foreground)


def apply(chart: pg.GraphicsView) -> None:
    """Re-color a chart's background, axes, and titles from the palette."""
    _set_defaults()
    background, foreground = colors()
    chart.setBackground(background)
    layout = getattr(chart, "ci", None)
    if layout is None:
        return
    for item in layout.items:
        if isinstance(item, pg.PlotItem):
            for name in ("left", "bottom", "right", "top"):
                axis = item.getAxis(name)
                axis.setPen(foreground)
                axis.setTextPen(foreground)
            title = item.titleLabel
            if title.text:
                title.setText(title.text, color=foreground)
            if item.legend is not None:
                item.legend.setLabelTextColor(foreground)
                for _sample, label in item.legend.items:
                    label.setText(label.text)  # setLabelTextColor doesn't redraw existing labels
        elif isinstance(item, pg.LabelItem) and item.text:
            item.setText(item.text, color=foreground)


def register(chart: pg.GraphicsView) -> None:
    """Theme ``chart`` now and whenever the appearance changes."""
    global _watching
    _charts.add(chart)
    apply(chart)
    if not _watching:
        hints = QGuiApplication.styleHints()
        # The palette updates just after the signal, so re-theme on the next tick.
        hints.colorSchemeChanged.connect(lambda _scheme: QTimer.singleShot(0, refresh_all))
        _watching = True


def refresh_all() -> None:
    for chart in list(_charts):
        apply(chart)


def style_readout(label: pg.TextItem) -> None:
    """Give a hover readout the chart's background and text colors (call before showing it).

    A fixed dark box makes theme-colored text, like the reference curve's, unreadable
    in light mode.
    """
    background, foreground = colors()
    fill = QColor(background)
    fill.setAlpha(235)
    label.fill = pg.mkBrush(fill)
    label.border = pg.mkPen(foreground, width=1)
    label.setColor(foreground)


def place_readout(label: pg.TextItem, plot: pg.PlotItem, x: float, y: float, gap: int = 12) -> None:
    """Put a hover readout beside the cursor at (x, y), kept fully inside the plot.

    Right of and above the cursor when it fits, otherwise the other side, and
    clamped to the plot area when it's wider than either side.
    """
    view = plot.vb
    area = view.sceneBoundingRect()
    cursor = view.mapViewToScene(QPointF(x, y))
    size = label.boundingRect()  # pixels: text items ignore the view's scaling
    width, height = size.width(), size.height()

    if cursor.x() + gap + width <= area.right():
        left = cursor.x() + gap
    elif cursor.x() - gap - width >= area.left():
        left = cursor.x() - gap - width
    else:
        left = max(area.left(), area.right() - width)
    if cursor.y() - gap - height >= area.top():
        top = cursor.y() - gap - height
    else:
        top = min(cursor.y() + gap, area.bottom() - height)

    label.setAnchor((0, 0))
    label.setPos(view.mapSceneToView(QPointF(left, max(area.top(), top))))
