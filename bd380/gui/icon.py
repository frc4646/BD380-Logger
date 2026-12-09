"""The app icon: a battery with a discharge curve, drawn with QPainter."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap


def render(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 1024.0

    # macOS-style rounded square background
    bg = QRectF(100 * s, 100 * s, 824 * s, 824 * s)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#1f2a36"))
    p.drawRoundedRect(bg, 185 * s, 185 * s)

    # Battery body + terminal
    pen = QPen(QColor("#e8edf2"), 44 * s)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(220 * s, 330 * s, 540 * s, 380 * s), 50 * s, 50 * s)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#e8edf2"))
    p.drawRoundedRect(QRectF(770 * s, 450 * s, 50 * s, 140 * s), 16 * s, 16 * s)

    # Discharge curve: flat plateau, then the knee down to cutoff
    curve = QPainterPath(QPointF(270 * s, 430 * s))
    curve.cubicTo(QPointF(450 * s, 450 * s), QPointF(580 * s, 470 * s), QPointF(630 * s, 520 * s))
    curve.cubicTo(QPointF(670 * s, 560 * s), QPointF(690 * s, 610 * s), QPointF(705 * s, 650 * s))
    cpen = QPen(QColor("#2ecc71"), 40 * s)
    cpen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(cpen)
    p.drawPath(curve)
    p.end()
    return img


def app_icon() -> QIcon:
    """Multi-resolution QIcon for windows and the tray. Needs a QGuiApplication."""
    icon = QIcon()
    for size in (16, 32, 64, 128, 256, 512):
        icon.addPixmap(QPixmap.fromImage(render(size)))
    return icon
