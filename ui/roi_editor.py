"""Normalized, resolution-independent region editor with letterbox-aware hit testing."""
from copy import deepcopy

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from config import default_config
from ui.widgets.settings import caption, checkbox


SHAPES = {
    'transition': ('Doorway transition','#ffbe55'),
    "entrance": ("Person detection ROI", "#58b3ff"),
    "presentation": ("ID card presentation ROI", "#5eeac0"),
    "outside": ("Outside ROI", "#58b3ff"),
    "door": ("Doorway ROI", "#bea8ff"),
    "inside": ("Inside ROI", "#5eeac0"),
    "entry_line": ("Entry line", "#4ce0b3"),
    "exit_line": ("Exit line", "#ff9f43"),
    "line": ("Entry line / Exit line", "#ffd165"),
    "ignored": ("Ignore ROI", "#ff8290"),
}
LINE_KEYS = ("line", "entry_line", "exit_line")
OPTIONAL_ROI_KEYS = ("outside", "door", "inside", "entry_line", "exit_line")


class Canvas(QWidget):
    def __init__(self, shapes):
        super().__init__()
        self.shapes = shapes
        self.selected = next(iter(shapes))
        self.dragging = None
        self.moving = None
        self.image = QImage()
        self.undo_stack = []
        self.setMinimumSize(320, 180)
        self.setCursor(Qt.CrossCursor)

    def set_frame(self, frame):
        if frame is None:
            self.image = QImage()
        else:
            height, width = frame.shape[:2]
            image = QImage(frame.data, width, height, frame.strides[0], QImage.Format_BGR888)
            self.image = image.scaled(1280, 720, Qt.KeepAspectRatio, Qt.FastTransformation)
            if self.image.size() == image.size():
                self.image = image.copy()
        self.update()

    def bounds(self):
        ratio = 16 / 9 if self.image.isNull() else self.image.width() / self.image.height()
        width = min(self.width() - 18, (self.height() - 18) * ratio)
        height = width / ratio
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def screen(self, point):
        rect = self.bounds()
        return QPointF(rect.x() + rect.width() * point[0], rect.y() + rect.height() * point[1])

    def normalized(self, point):
        rect = self.bounds()
        return [round(max(0.0, min(1.0, value)), 6) for value in
                ((point.x() - rect.x()) / rect.width(), (point.y() - rect.y()) / rect.height())]

    def keys(self):
        existing = [k for k in self.shapes if k not in ("ignored", "reverse")]
        extra = [k for k in OPTIONAL_ROI_KEYS if k not in self.shapes]
        return existing + extra + list(range(len(self.shapes.get("ignored", []))))

    def points(self, key):
        return self.shapes["ignored"][key] if isinstance(key, int) else self.shapes.get(key, [])

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#101e35"))
            painter.drawRoundedRect(self.rect(), 9, 9)
            if self.image.isNull():
                painter.fillRect(self.bounds(), QColor("#20334e"))
                painter.setPen(QColor("#b9c9dd"))
                painter.drawText(self.bounds().translated(0, -23), Qt.AlignCenter,
                                 "Waiting for a camera frame")
            else:
                painter.drawImage(self.bounds(), self.image)
                painter.fillRect(self.bounds(), QColor(0, 14, 40, 42))
            for key in sorted(self.keys(), key=lambda k: k == self.selected):
                active = key == self.selected
                points = QPolygonF([self.screen(p) for p in self.points(key)])
                color = QColor(SHAPES["ignored" if isinstance(key, int) else key][1])
                fill = QColor(color)
                fill.setAlpha(38 if active else 12)
                painter.setBrush(fill)
                if not active:
                    color.setAlpha(155)
                painter.setPen(QPen(color, 2.5 if active else 1.4,
                                    Qt.SolidLine if active or key in LINE_KEYS else Qt.DashLine))
                if len(points) == 2:
                    painter.drawLine(points[0], points[1])
                    import math
                    p0, p1 = (points[1], points[0]) if self.shapes.get("reverse") else (points[0], points[1])
                    angle = math.atan2(p1.y()-p0.y(), p1.x()-p0.x())
                    end = p1
                    painter.drawPolyline(QPolygonF([QPointF(end.x()-12*math.cos(angle-.45), end.y()-12*math.sin(angle-.45)),
                                                    end, QPointF(end.x()-12*math.cos(angle+.45), end.y()-12*math.sin(angle+.45))]))
                elif len(points) > 2:
                    painter.drawPolygon(points)
                if active:
                    painter.setPen(QPen(QColor("#142844"), 1.5))
                    painter.setBrush(color)
                    for point in points:
                        painter.drawEllipse(point, 5.5, 5.5)

    def mousePressEvent(self, event):
        if not isinstance(self.selected, int) and self.selected not in self.shapes:
            points = self.shapes.setdefault(self.selected, [])
        else:
            points = self.points(self.selected)
        if event.button() in (Qt.LeftButton, Qt.RightButton):
            self.undo_stack.append(deepcopy(self.shapes))
            self.undo_stack = self.undo_stack[-30:]
        if event.button() == Qt.LeftButton and event.modifiers() & Qt.ShiftModifier and points:
            self.moving = (self.normalized(event.position()), deepcopy(points))
            return
        for index, point in enumerate(points):
            if QLineF(self.screen(point), event.position()).length() <= 10:
                if event.button() == Qt.RightButton:
                    points.pop(index)
                    self.update()
                elif event.button() == Qt.LeftButton:
                    self.dragging = index
                return
        if (event.button() == Qt.LeftButton and self.bounds().contains(event.position())
                and (self.selected not in LINE_KEYS or len(points) < 2)):
            points.append(self.normalized(event.position()))
            self.dragging = len(points) - 1
            self.update()

    def mouseMoveEvent(self, event):
        if self.moving:
            origin, points = self.moving
            now = self.normalized(event.position())
            dx = max(-min(p[0] for p in points), min(1-max(p[0] for p in points), now[0]-origin[0]))
            dy = max(-min(p[1] for p in points), min(1-max(p[1] for p in points), now[1]-origin[1]))
            self.points(self.selected)[:] = [[p[0]+dx, p[1]+dy] for p in points]
            self.update(); return
        if self.dragging is not None:
            self.points(self.selected)[self.dragging] = self.normalized(event.position())
            self.update()

    def mouseReleaseEvent(self, _event):
        self.dragging = None
        self.moving = None


class RoiEditor(QWidget):
    def __init__(self, camera, shapes):
        super().__init__()
        self.camera = camera
        self._original_keys = set(shapes)
        self.shapes = deepcopy(shapes)
        self.canvas = Canvas(self.shapes)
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
        self.remove = QPushButton("Remove")
        self.remove.clicked.connect(self.remove_region)
        toolbar.addWidget(self.remove)
        layout.addLayout(toolbar)
        self.refresh()
        layout.addWidget(self.canvas, 1)
        layout.addWidget(caption("Drag a point to move it. Click to add a point or right-click one "
                                 "to delete it. Redraw starts a fresh shape.", True))
        self.reverse = checkbox("Reverse entry and exit direction", self.shapes.get("reverse", False))
        self.reverse.toggled.connect(self._reverse)
        layout.addWidget(self.reverse)

    def _reverse(self, checked):
        if checked or "reverse" in self._original_keys:
            self.shapes["reverse"] = checked
        else:
            self.shapes.pop("reverse", None)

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
        self.selector.setCurrentIndex(index)
        self.selector.blockSignals(False)
        self._select()

    def _select(self):
        self.canvas.selected = self.selector.currentData()
        self.canvas.dragging = None
        ignored = isinstance(self.canvas.selected, int)
        self.remove.setEnabled(ignored)
        self.canvas.update()

    def redraw(self):
        self.canvas.undo_stack.append(deepcopy(self.shapes))
        if isinstance(self.canvas.selected, int):
            self.shapes["ignored"][self.canvas.selected].clear()
        elif self.canvas.selected in self.shapes:
            self.shapes[self.canvas.selected].clear()
        self.canvas.update()

    def undo(self):
        if self.canvas.undo_stack:
            previous = self.canvas.undo_stack.pop()
            self.shapes.clear()
            self.shapes.update(previous)
            self.refresh()

    def reset(self):
        key = self.canvas.selected
        if isinstance(key, int):
            self.remove_region()
        elif key not in self._original_keys:
            self.shapes.pop(key, None)
            self.canvas.update()
        else:
            fallback = 'vault' if 'line' in self.shapes else 'entrance'
            defaults = default_config()["roi"].get(self.camera, default_config()['roi'][fallback])
            self.shapes[key] = deepcopy(defaults[key]) if key in defaults else []
            self.canvas.update()

    def add_region(self):
        self.shapes["ignored"].append([])
        self.refresh(len(self.canvas.keys()) - 1)

    def remove_region(self):
        if isinstance(self.canvas.selected, int):
            self.shapes["ignored"].pop(self.canvas.selected)
            self.refresh()
