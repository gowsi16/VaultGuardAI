"""Normalized, resolution-independent region editor with letterbox-aware hit testing."""
from copy import deepcopy
import math

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from config import default_config
from ui.widgets.settings import caption, checkbox

SHAPES = {
    'transition': ('Doorway transition', '#ffbe55'),
    "outside": ("Outside ROI", "#58b3ff"),
    "door": ("Doorway ROI", "#bea8ff"),
    "inside": ("Inside ROI", "#5eeac0"),
    "entrance": ("Person detection ROI", "#38bdf8"),
    "presentation": ("ID card presentation ROI", "#5eeac0"),
    "entry_line": ("Entry line", "#4ce0b3"),
    "exit_line": ("Exit line", "#ff9f43"),
    "line": ("Entry line / Exit line", "#ffd165"),
    "ignored": ("Ignore region", "#ff8290"),
    "detection": ("Detection region", "#38bdf8"),
    "approach": ("Approach region", "#60a5fa"),
    "rfid": ("RFID zone", "#c084fc"),
    "restricted": ("Restricted region", "#f87171"),
    "exclusion": ("Exclusion region", "#fb7185"),
    "direction": ("Direction line", "#ffd165"),
}
LINE_KEYS = ("line", "entry_line", "exit_line", "direction")
OPTIONAL_ROI_KEYS = (
    "outside",
    "door",
    "inside",
    "entrance",
    "presentation",
    "entry_line",
    "exit_line",
)


class Canvas(QWidget):
    changed = Signal()

    def __init__(self, shapes):
        super().__init__()
        self.shapes = shapes
        self.dragging = None
        self.moving = None
        self.image = QImage()
        self.undo_stack = []
        self.status_text = "Connect camera or start stream to preview"
        self.status_error = False
        self.selected = next(iter(self.keys()), "outside")
        self.setMinimumSize(320, 220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.CrossCursor)

    def _push_undo(self):
        self.undo_stack.append(deepcopy(self.shapes))
        self.undo_stack = self.undo_stack[-30:]

    def set_frame(self, frame):
        if frame is None:
            self.image = QImage()
        else:
            if not frame.flags.c_contiguous:
                frame = np.ascontiguousarray(frame)
            height, width = frame.shape[:2]
            image = QImage(frame.data, width, height, frame.strides[0], QImage.Format_BGR888)
            self.image = image.copy()
            self.status_text = ""
            self.status_error = False
        self.update()

    def set_status(self, status, details=""):
        status = (status or "").strip()
        details = (details or "").strip()
        if status == "Connecting":
            if self.image.isNull():
                self.status_text = f"Connecting to camera...\n{details}" if details else "Connecting to camera..."
            else:
                self.status_text = f"Reconnecting...\n{details}" if details else "Reconnecting..."
            self.status_error = False
        elif status in ("Disconnected", "Disabled", "Removed"):
            self.image = QImage()
            self.status_text = (
                f"Camera {status.lower()}.\n{details}"
                if details else
                f"Camera {status.lower()}. Connect Camera to view live preview."
            )
            self.status_error = False
        elif status in ("Offline", "Frozen"):
            detail_msg = details or "Check the RTSP URL, credentials, or USB camera index."
            self.status_text = f"Stream {status.lower()}: {detail_msg}"
            self.status_error = True
        elif status == "Live":
            self.status_error = False
            self.status_text = "" if not self.image.isNull() else "Connected — waiting for first video frame..."
        else:
            self.status_error = False
            self.status_text = f"{status}: {details}".strip(": ") if self.image.isNull() else ""
        self.update()

    def bounds(self):
        ratio = 16 / 9 if self.image.isNull() or self.image.height() <= 0 else self.image.width() / self.image.height()
        avail_w = max(1.0, self.width() - 12.0)
        avail_h = max(1.0, self.height() - 12.0)
        width = min(avail_w, avail_h * ratio)
        height = width / ratio
        return QRectF((self.width() - width) / 2.0, (self.height() - height) / 2.0, width, height)

    def screen(self, point):
        rect = self.bounds()
        return QPointF(rect.x() + rect.width() * point[0], rect.y() + rect.height() * point[1])

    def normalized(self, point):
        rect = self.bounds()
        if rect.width() <= 0 or rect.height() <= 0:
            return [0.0, 0.0]
        return [round(max(0.0, min(1.0, value)), 6) for value in
                ((point.x() - rect.x()) / rect.width(), (point.y() - rect.y()) / rect.height())]

    def keys(self):
        existing = [k for k in self.shapes if k not in ("ignored", "reverse")]
        extra = [k for k in OPTIONAL_ROI_KEYS if k not in self.shapes]
        return existing + extra + list(range(len(self.shapes.get("ignored", []))))

    def points(self, key):
        return self.shapes["ignored"][key] if isinstance(key, int) else self.shapes.get(key, [])

    def _shape_meta(self, key):
        shape_key = "ignored" if isinstance(key, int) else key
        if shape_key in SHAPES:
            return SHAPES[shape_key]
        return (str(shape_key).replace("_", " ").title(), "#58b3ff")

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#0d1729"))
            painter.drawRoundedRect(self.rect(), 9, 9)
            rect = self.bounds()
            if self.image.isNull():
                painter.fillRect(rect, QColor("#2a1721") if self.status_error else QColor("#182942"))
                painter.setPen(QPen(QColor("#f87171") if self.status_error else QColor("#2a4162"), 1.2))
                painter.drawRect(rect)
                painter.setPen(QColor("#fecaca") if self.status_error else QColor("#cbd5e1"))
                message = self.status_text or "Waiting for camera frame..."
                painter.drawText(rect.adjusted(24, 24, -24, -44), Qt.AlignCenter | Qt.TextWordWrap, message)
            else:
                painter.drawImage(rect, self.image)
                painter.fillRect(rect, QColor(0, 14, 40, 28))
                if self.status_text:
                    banner = QRectF(rect.x() + 10, rect.y() + 10, max(120.0, rect.width() - 20), 34)
                    bg = QColor(127, 29, 29, 215) if self.status_error else QColor(15, 23, 42, 200)
                    painter.setPen(QColor("#f87171") if self.status_error else QColor("#38bdf8"))
                    painter.setBrush(bg)
                    painter.drawRoundedRect(banner, 6, 6)
                    painter.setPen(QColor("#fef2f2") if self.status_error else QColor("#e2e8f0"))
                    painter.drawText(banner.adjusted(10, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft, self.status_text)

            label_font = QFont(painter.font())
            label_font.setPointSize(9)
            label_font.setBold(True)
            painter.setFont(label_font)

            for key in sorted(self.keys(), key=lambda k: k == self.selected):
                active = key == self.selected
                raw_points = self.points(key)
                if not raw_points:
                    continue
                points = QPolygonF([self.screen(p) for p in raw_points])
                label, hex_color = self._shape_meta(key)
                color = QColor(hex_color)
                fill = QColor(color)
                fill.setAlpha(42 if active else 14)
                painter.setBrush(fill)
                if not active:
                    color.setAlpha(170)
                painter.setPen(QPen(color, 2.5 if active else 1.5,
                                    Qt.SolidLine if active or key in LINE_KEYS else Qt.DashLine))
                if len(points) == 2:
                    p0, p1 = points[0], points[1]
                    painter.drawLine(p0, p1)
                    if key in LINE_KEYS:
                        dx, dy = p1.x() - p0.x(), p1.y() - p0.y()
                        seg_len = math.hypot(dx, dy)
                        if seg_len > 4.0:
                            nx, ny = -dy / seg_len, dx / seg_len
                            if self.shapes.get("reverse"):
                                nx, ny = -nx, -ny
                            mid = QPointF((p0.x() + p1.x()) / 2.0, (p0.y() + p1.y()) / 2.0)
                            tip = QPointF(mid.x() + nx * 28.0, mid.y() + ny * 28.0)
                            painter.drawLine(mid, tip)
                            angle = math.atan2(ny, nx)
                            painter.drawPolyline(QPolygonF([
                                QPointF(tip.x() - 10 * math.cos(angle - 0.45), tip.y() - 10 * math.sin(angle - 0.45)),
                                tip,
                                QPointF(tip.x() - 10 * math.cos(angle + 0.45), tip.y() - 10 * math.sin(angle + 0.45)),
                            ]))
                            dir_label = {"entry_line": "ENTRY", "exit_line": "EXIT"}.get(key, "CROSS")
                            painter.drawText(QRectF(tip.x() - 36, tip.y() - 20, 72, 18), Qt.AlignCenter, dir_label)
                elif len(points) > 2:
                    painter.drawPolygon(points)
                if active or len(points) >= 3:
                    anchor = points[0]
                    tag = f"Ignore {key + 1}" if isinstance(key, int) else label
                    painter.drawText(QPointF(anchor.x() + 6, max(rect.y() + 14, anchor.y() - 6)), tag)
                if active:
                    painter.setPen(QPen(QColor("#142844"), 1.5))
                    painter.setBrush(color)
                    for point in points:
                        painter.drawEllipse(point, 5.5, 5.5)

    def _selected_points(self, create=False):
        if isinstance(self.selected, int):
            ignored = self.shapes.setdefault("ignored", [])
            if 0 <= self.selected < len(ignored):
                return ignored[self.selected]
            return []
        if create and self.selected not in self.shapes:
            return self.shapes.setdefault(self.selected, [])
        return self.shapes.get(self.selected, [])

    def mousePressEvent(self, event):
        if self.selected is None:
            return
        in_bounds = self.bounds().contains(event.position())
        existing = self._selected_points(create=False)

        if event.button() == Qt.LeftButton and event.modifiers() & Qt.ShiftModifier:
            if existing and in_bounds:
                self._push_undo()
                self.moving = (self.normalized(event.position()), deepcopy(existing))
            return

        for index, point in enumerate(existing):
            if QLineF(self.screen(point), event.position()).length() <= 10:
                self._push_undo()
                if event.button() == Qt.RightButton:
                    existing.pop(index)
                    self.changed.emit()
                    self.update()
                elif event.button() == Qt.LeftButton:
                    self.dragging = index
                return

        if (event.button() == Qt.LeftButton and in_bounds
                and (self.selected not in LINE_KEYS or len(existing) < 2)):
            self._push_undo()
            points = self._selected_points(create=True)
            points.append(self.normalized(event.position()))
            self.dragging = len(points) - 1
            self.changed.emit()
            self.update()

    def mouseMoveEvent(self, event):
        if self.moving:
            origin, points = self.moving
            now = self.normalized(event.position())
            dx = max(-min(p[0] for p in points), min(1 - max(p[0] for p in points), now[0] - origin[0]))
            dy = max(-min(p[1] for p in points), min(1 - max(p[1] for p in points), now[1] - origin[1]))
            self.points(self.selected)[:] = [[round(p[0] + dx, 6), round(p[1] + dy, 6)] for p in points]
            self.update()
            return
        if self.dragging is not None:
            self.points(self.selected)[self.dragging] = self.normalized(event.position())
            self.update()

    def mouseReleaseEvent(self, _event):
        if self.dragging is not None or self.moving is not None:
            self.changed.emit()
        self.dragging = None
        self.moving = None

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            points = self._selected_points(create=False)
            if points:
                self._push_undo()
                if event.modifiers() & Qt.ShiftModifier:
                    points.clear()
                else:
                    points.pop()
                self.changed.emit()
                self.update()
                event.accept()
                return
        super().keyPressEvent(event)


class RoiEditor(QWidget):
    def __init__(self, camera, shapes):
        super().__init__()
        self.camera = camera
        self._original_keys = set(shapes)
        self.shapes = deepcopy(shapes)
        self.canvas = Canvas(self.shapes)
        self.canvas.changed.connect(self._update_controls)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        toolbar = QHBoxLayout()
        self.selector = QComboBox()
        self.selector.setMinimumHeight(32)
        self.selector.currentIndexChanged.connect(self._select)
        toolbar.addWidget(self.selector, 1)
        for label, action in (("Redraw", self.redraw), ("Reset", self.reset),
                              ("+ Ignore", self.add_region)):
            button = QPushButton(label)
            button.clicked.connect(action)
            toolbar.addWidget(button)
        undo = QPushButton("Undo")
        undo.clicked.connect(self.undo)
        toolbar.addWidget(undo)
        self.remove = QPushButton("Delete")
        self.remove.clicked.connect(self.remove_region)
        toolbar.addWidget(self.remove)
        layout.addLayout(toolbar)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(caption("Click inside the live preview to add points, drag vertices to adjust, "
                                 "Shift-drag inside the video to move a region, or right-click / press Delete to remove points.", True))
        self.reverse = checkbox("Reverse entry and exit direction", self.shapes.get("reverse", False))
        self.reverse.toggled.connect(self._reverse)
        layout.addWidget(self.reverse)
        self.refresh()

    def _reverse(self, checked):
        self.canvas._push_undo()
        if checked or "reverse" in self._original_keys:
            self.shapes["reverse"] = checked
        else:
            self.shapes.pop("reverse", None)
        self.canvas.update()

    def export_shapes(self):
        exported = {}
        for key, value in self.shapes.items():
            if key == "reverse":
                if key in self._original_keys or value:
                    exported[key] = bool(value)
            elif key == "ignored":
                if key in self._original_keys or value:
                    exported[key] = deepcopy(value)
            elif key in self._original_keys or value:
                exported[key] = deepcopy(value)
        return exported

    def refresh(self, index=0):
        self.selector.blockSignals(True)
        self.selector.clear()
        for key in self.canvas.keys():
            label = f"Ignore {key + 1}" if isinstance(key, int) else SHAPES[key][0]
            self.selector.addItem(label, key)
        if self.selector.count():
            self.selector.setCurrentIndex(max(0, min(index, self.selector.count() - 1)))
        self.selector.blockSignals(False)
        self._select()

    def _update_controls(self):
        if not hasattr(self, "remove"):
            return
        key = self.canvas.selected
        has_points = bool(self.canvas.points(key))
        self.remove.setEnabled(isinstance(key, int) or has_points)

    def _select(self):
        self.canvas.selected = self.selector.currentData()
        self.canvas.dragging = None
        self.canvas.moving = None
        self._update_controls()
        self.canvas.update()

    def redraw(self):
        self.canvas._push_undo()
        if isinstance(self.canvas.selected, int):
            self.shapes["ignored"][self.canvas.selected].clear()
        elif self.canvas.selected in self.shapes:
            self.shapes[self.canvas.selected].clear()
        self._update_controls()
        self.canvas.update()

    def undo(self):
        if self.canvas.undo_stack:
            selected_key = self.canvas.selected
            previous = self.canvas.undo_stack.pop()
            self.shapes.clear()
            self.shapes.update(previous)
            self.reverse.blockSignals(True)
            self.reverse.setChecked(bool(self.shapes.get("reverse", False)))
            self.reverse.blockSignals(False)
            self.refresh()
            idx = self.selector.findData(selected_key)
            if idx >= 0:
                self.selector.setCurrentIndex(idx)

    def reset(self):
        key = self.canvas.selected
        self.canvas._push_undo()
        if isinstance(key, int):
            self.remove_region()
            return
        if key not in self._original_keys:
            self.shapes.pop(key, None)
        else:
            fallback = 'vault' if 'line' in self.shapes else 'entrance'
            defaults = default_config()["roi"].get(self.camera, default_config()['roi'][fallback])
            self.shapes[key] = deepcopy(defaults[key]) if key in defaults else []
        self._update_controls()
        self.canvas.update()

    def add_region(self):
        self.canvas._push_undo()
        self.shapes.setdefault("ignored", []).append([])
        self.refresh(len(self.canvas.keys()) - 1)

    def remove_region(self):
        key = self.canvas.selected
        if isinstance(key, int):
            self.canvas._push_undo()
            self.shapes["ignored"].pop(key)
            self.refresh()
        elif key is not None:
            self.canvas._push_undo()
            if key in self._original_keys:
                self.shapes[key] = []
            else:
                self.shapes.pop(key, None)
            self._update_controls()
            self.canvas.update()
