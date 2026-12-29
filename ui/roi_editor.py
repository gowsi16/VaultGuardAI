"""Normalized, resolution-independent region editor with letterbox-aware hit testing."""
from copy import deepcopy

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from config import default_config
from ui.widgets.settings import caption, checkbox


SHAPES = {
    'transition': ('Doorway transition','#ffbe55'),
    "entrance": ("Entrance", "#58b3ff"),
    "presentation": ("ID presentation", "#5eeac0"),
    "door": ("Door", "#bea8ff"),
    "inside": ("Inside", "#5eeac0"),
    "outside": ("Outside", "#58b3ff"),
    "line": ("Entry / exit line", "#ffd165"),
    "ignored": ("Ignore", "#ff8290"),
}


class Canvas(QWidget):
    def __init__(self, shapes):
        super().__init__()
        self.shapes = shapes
        self.selected = next(iter(shapes))
        self.dragging = None
        self.moving = None
        self.image = QImage()
        self.setMinimumSize(350, 220)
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
        return ([k for k in self.shapes if k not in ("ignored", "reverse")] +
                list(range(len(self.shapes["ignored"]))))

    def points(self, key):
        return self.shapes["ignored"][key] if isinstance(key, int) else self.shapes[key]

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
                                    Qt.SolidLine if active or key == "line" else Qt.DashLine))
                if len(points) == 2:
                    painter.drawLine(points[0], points[1])
                    import math
                    angle = math.atan2(points[1].y()-points[0].y(), points[1].x()-points[0].x())
                    end = points[1]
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
        points = self.points(self.selected)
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
                and (self.selected != "line" or len(points) < 2)):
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
        self.remove = QPushButton("Remove")
        self.remove.clicked.connect(self.remove_region)
        toolbar.addWidget(self.remove)
        layout.addLayout(toolbar)
        self.refresh()
        layout.addWidget(self.canvas, 1)
        layout.addWidget(caption("Drag a point to move it. Click to add a point or right-click one "
                                 "to delete it. Redraw starts a fresh shape.", True))
        if 'reverse' in self.shapes:
            self.reverse = checkbox("Reverse entry and exit direction", self.shapes["reverse"])
            self.reverse.toggled.connect(self._reverse)
            layout.addWidget(self.reverse)

    def _reverse(self, checked):
        self.shapes["reverse"] = checked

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
        self.canvas.points(self.canvas.selected).clear()
        self.canvas.update()

    def reset(self):
        key = self.canvas.selected
        if isinstance(key, int):
            self.remove_region()
        else:
            fallback = 'vault' if 'line' in self.shapes else 'entrance'
            self.shapes[key] = default_config()["roi"].get(self.camera, default_config()['roi'][fallback])[key]
            self.canvas.update()

    def add_region(self):
        self.shapes["ignored"].append([])
        self.refresh(len(self.canvas.keys()) - 1)

    def remove_region(self):
        if isinstance(self.canvas.selected, int):
            self.shapes["ignored"].pop(self.canvas.selected)
            self.refresh()
