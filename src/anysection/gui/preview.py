"""Profile sketch: the web and flange rectangles of a beam section on its plate."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

_FILL = QColor("#dce9fb")
_EDGE = QColor("#245fab")
_PLATE = QColor("#8592a4")
_TEXT = QColor("#54647a")


def profile_rectangles(profile: str, kwargs_mm: dict) -> list[tuple[float, float, float, float]]:
    """Rectangles ``(x0, z0, x1, z1)`` measured from the plate attachment line.

    Drawing layout only, in the same arrangement ANYfem uses (web standing on the
    plate, flange on top); engineering properties come from ANYfeSolver.
    """
    hw = kwargs_mm.get("web_height", 0.0)
    tw = kwargs_mm.get("web_thickness", 0.0)
    b = kwargs_mm["flange_width"]
    tf = kwargs_mm["flange_thickness"]
    if profile == "T-bar":
        return [(-tw / 2, 0.0, tw / 2, hw), (-b / 2, hw, b / 2, hw + tf)]
    if profile in ("Angle", "L-bulb"):
        return [(0.0, 0.0, tw, hw), (0.0, hw, b, hw + tf)]
    return [(-b / 2, 0.0, b / 2, tf)]  # flat bar: flange_width (y) x flange_thickness (z)


class ProfilePreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rects: list[tuple[float, float, float, float]] = []
        self._caption = ""
        self._labels: list[tuple[str, float, float, str]] = []  # text, x, z, anchor
        self.setMinimumHeight(210)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def clear(self) -> None:
        self._rects, self._caption, self._labels = [], "", []
        self.update()

    def set_profile(self, profile: str, kwargs_mm: dict, caption: str = "") -> None:
        self._rects = profile_rectangles(profile, kwargs_mm)
        self._caption = caption
        hw = kwargs_mm.get("web_height", 0.0)
        tw = kwargs_mm.get("web_thickness", 0.0)
        b = kwargs_mm["flange_width"]
        tf = kwargs_mm["flange_thickness"]
        fmt = lambda v: f"{v:.1f}".rstrip("0").rstrip(".")
        if profile == "Flatbar":
            self._labels = [(f"{fmt(b)}", 0.0, tf, "above"), (f"{fmt(tf)}", b / 2, tf / 2, "right")]
        elif profile == "T-bar":
            self._labels = [
                (f"b {fmt(b)}", 0.0, hw + tf, "above"),
                (f"tf {fmt(tf)}", b / 2, hw + tf / 2, "right"),
                (f"hw {fmt(hw)}", -tw / 2, hw / 2, "left"),
                (f"tw {fmt(tw)}", tw / 2, hw / 2, "right"),
            ]
        else:
            self._labels = [
                (f"b {fmt(b)}", b / 2, hw + tf, "above"),
                (f"tf {fmt(tf)}", b, hw + tf / 2, "right"),
                (f"hw {fmt(hw)}", 0.0, hw / 2, "left"),
                (f"tw {fmt(tw)}", tw, hw / 2, "right"),
            ]
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("white"))
        painter.setPen(QPen(QColor("#dce2eb")))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        if not self._rects:
            painter.setPen(_TEXT)
            painter.drawText(self.rect(), Qt.AlignCenter, "Select a section")
            return

        x_min = min(r[0] for r in self._rects)
        x_max = max(r[2] for r in self._rects)
        z_max = max(r[3] for r in self._rects)
        margin_x, margin_top, margin_bottom = 64, 36, 40
        width, height = self.width() - 2 * margin_x, self.height() - margin_top - margin_bottom
        span_x, span_z = max(x_max - x_min, 1e-9), max(z_max, 1e-9)
        scale = max(min(width / span_x, height / span_z), 1e-9)
        x_off = margin_x + (width - span_x * scale) / 2 - x_min * scale
        z_base = margin_top + (height + span_z * scale) / 2

        def point(x: float, z: float) -> QPointF:
            return QPointF(x_off + x * scale, z_base - z * scale)

        # plate attachment line
        painter.setPen(QPen(_PLATE, 3))
        painter.drawLine(point(x_min - span_x * 0.35, 0.0), point(x_max + span_x * 0.35, 0.0))
        painter.setPen(_TEXT)
        painter.setFont(QFont(self.font().family(), 8))
        painter.drawText(
            QPointF(margin_x * 0.25, z_base + 14), "plate"
        )

        # the union of the rectangles is one outline, with no seam between web and flange
        shape = QPainterPath()
        for x0, z0, x1, z1 in self._rects:
            piece = QPainterPath()
            piece.addRect(QRectF(point(x0, z1), point(x1, z0)))
            shape = shape.united(piece)
        painter.setPen(QPen(_EDGE, 1.5))
        painter.setBrush(QBrush(_FILL))
        painter.drawPath(shape)

        painter.setPen(_TEXT)
        for text, x, z, anchor in self._labels:
            p = point(x, z)
            if anchor == "above":
                painter.drawText(QRectF(p.x() - 40, p.y() - 22, 80, 16), Qt.AlignCenter, text)
            elif anchor == "left":
                painter.drawText(QRectF(p.x() - 74, p.y() - 8, 70, 16), Qt.AlignRight | Qt.AlignVCenter, text)
            else:
                painter.drawText(QRectF(p.x() + 6, p.y() - 8, 70, 16), Qt.AlignLeft | Qt.AlignVCenter, text)

        if self._caption:
            painter.drawText(
                QRectF(0, self.height() - 26, self.width(), 20), Qt.AlignCenter, self._caption
            )
