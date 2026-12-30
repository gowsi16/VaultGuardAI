"""Paint only the newest frame. Keep evidence pixels separate from the optional overlay."""
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from ui.icons import icon


class Viewport(QWidget):
    def __init__(self, source, diagnostic=False):
        super().__init__()
        self.source = source
        self.diagnostic = diagnostic
        self.setMinimumHeight(100)
        self.camera = icon("camera", "#97aec9", 36).pixmap(36)
        self.people = icon("users", "#e6efff", 16).pixmap(16)

    def mouseDoubleClickEvent(self, event):
        if not self.diagnostic and event.button() == Qt.LeftButton:
            self.source.fullscreen()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        mask = QPainterPath()
        mask.addRoundedRect(QRectF(0, -10, self.width(), self.height() + 10), 10, 10)
        p.setClipPath(mask)
        grad = QLinearGradient(0, 0, self.width(), self.height())
        grad.setColorAt(0, QColor("#1e334e"))
        grad.setColorAt(1, QColor("#0e1c31"))
        p.fillRect(self.rect(), grad)
        image = self.source.image
        if image.isNull():
            self._empty(p)
        else:
            rect = QRect(QPoint(), image.size().scaled(self.size(), Qt.KeepAspectRatio))
            rect.moveCenter(self.rect().center())
            p.drawImage(rect, image)
            if self.source.overlay.isChecked() or self.diagnostic:
                self._boxes(p, rect)
        if self.diagnostic:
            font = p.font()
            font.setPixelSize(12)
            p.setFont(font)
            text = (f"{self.source.visible} ROI persons" if self.source.status.text().endswith('LIVE')
                    else self.source.status.text().replace('●', '').strip())
            pill = QRect(12, self.height() - 37, p.fontMetrics().horizontalAdvance(text) + 44, 26)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(6, 18, 36, 175))
            p.drawRoundedRect(pill, 6, 6)
            p.drawPixmap(pill.x() + 9, pill.y() + 5, self.people)
            p.setPen(Qt.white)
            p.drawText(pill.adjusted(31, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
        p.end()

    def _empty(self, p):
        # An intentionally empty screen cannot be mistaken for a live image.
        center = self.rect().center()
        p.setPen(QPen(QColor(146, 178, 221, 14), 1))
        for x in range(center.x() % 42, self.width(), 42):
            p.drawLine(x, 0, x, self.height())
        for y in range(center.y() % 42, self.height(), 42):
            p.drawLine(0, y, self.width(), y)
        p.setPen(QPen(QColor("#59718d"), 2))
        for dx, dy in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
            x, y = center.x() + dx * 30, center.y() - 14 + dy * 23
            p.drawLine(x, y, x - dx * 10, y)
            p.drawLine(x, y, x, y - dy * 10)
        p.drawPixmap(center.x() - 18, center.y() - 32, self.camera)
        p.setPen(QColor("#c1cee3"))
        p.drawText(0, center.y() + 16, self.width(), 21, Qt.AlignCenter, self.source.empty_text)

    def _boxes(self, painter, rect):
        painter.save()
        painter.setClipRect(rect, Qt.IntersectClip)
        sx = rect.width() / self.source.frame_size[0]
        sy = rect.height() / self.source.frame_size[1]
        for region in self.source.regions if self.diagnostic else ():
            points = QPolygonF([QPointF(rect.x() + x * rect.width(), rect.y() + y * rect.height()) for x, y in region['points']])
            painter.setPen(QPen(QColor('#ffd165'), 2))
            painter.setBrush(Qt.NoBrush)
            if len(points) == 2:
                painter.drawLine(points[0], points[1])
            elif len(points) >= 3:
                painter.drawPolygon(points)
            if points:
                painter.drawText(points[0], region['kind'])
        colors = {'person': QColor('#52e5bb'), 'card': QColor('#38bdf8'), 'face': QColor('#a78bfa')}
        for entry in self.source.boxes:
            x1, y1, x2, y2, label = entry[:5]
            kind = entry[5] if len(entry) > 5 else ('card' if str(label) == 'ID card' else 'face' if str(label) == 'Face' else 'person')
            if not self.diagnostic and kind != 'person':
                continue
            box = QRectF(rect.x() + x1 * sx, rect.y() + y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy)
            color = colors.get(kind, colors['person'])
            painter.setPen(QPen(color, 2))
            painter.drawRect(box)
            if self.diagnostic:
                title = QRectF(box.x(), max(rect.top(), box.y() - 20),
                               painter.fontMetrics().horizontalAdvance(str(label)) + 12, 20)
                painter.fillRect(title, color)
                painter.setPen(QColor("#081a30"))
                painter.drawText(title, Qt.AlignCenter, str(label))
        painter.restore()


def _tool(symbol, tooltip):
    button = QToolButton()
    button.setIcon(icon(symbol))
    button.setIconSize(QSize(16, 16))
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    button.setCursor(Qt.PointingHandCursor)
    button.setStyleSheet("""
        QToolButton { border: 0; padding: 6px; background: transparent; border-radius: 6px; }
        QToolButton:hover, QToolButton:checked { background: #25415e; }
    """)
    return button


class LiveCamera(QFrame):
    def __init__(self, title, overlay):
        super().__init__()
        self.setObjectName("card")
        self.title = title
        self._frame = None
        self.image = QImage()
        self.frame_size=(1,1)
        self.preview_size=(1280,720)
        self.boxes = []
        self.regions = []
        self.visible = 0
        self.empty_text = "Connecting to camera"
        self.diagnostic_text = ""
        self.expanded = None
        self.expanded_info = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(14, 6, 10, 6)
        header.setSpacing(7)
        label = QLabel(title)
        label.setStyleSheet("font-weight: 650; font-size: 12px; letter-spacing: 0.6px;")
        header.addWidget(label)
        header.addStretch()
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        header.addWidget(self.status, 0, Qt.AlignVCenter)
        self.overlay = _tool("layers", "Show detection boxes")
        self.overlay.setCheckable(True)
        self.overlay.setChecked(True)
        self.overlay.hide()
        self.overlay.toggled.connect(self.repaint_views)
        header.addWidget(self.overlay)
        expand = _tool("expand", "Full screen")
        expand.clicked.connect(self.fullscreen)
        header.addWidget(expand)
        self.viewport = Viewport(self)
        layout.addLayout(header)
        layout.addWidget(self.viewport, 1)
        self.info=QLabel()
        self.info.setTextFormat(Qt.PlainText)
        self.info.setWordWrap(True)
        self.info.setStyleSheet('color:#c8d8eb;padding:5px;font-size:11px;')
        self.info.hide();layout.addWidget(self.info)
        self.set_status("Connecting", "")

    def set_status(self, status, details):
        self.setToolTip(details)
        if status == "Live":
            fg, bg = "#047956", "#dcf9ee"
        else:
            self.image = QImage()
            self._frame = None
            self.boxes = []
            self.visible = 0
            self.empty_text = {
                "Offline": "Camera disconnected", "Disconnected": "Camera disconnected",
                "Disabled": "Camera disabled",
                "Connecting": "Connecting to camera", "Ended": "End of recording"
            }.get(status, status)
            fg, bg = ("#fecaca", "#4b1d29") if status == "Offline" else ("#b8cbe3", "#26364c")
        self.status.setText("●  " + status.upper())
        self.status.setStyleSheet(f"color:{fg}; background:{bg}; border-radius:9px;"
                                  "font-size:10px; font-weight:700; padding:3px 9px;")
        self.repaint_views()

    def set_frame(self, frame, boxes):
        # Retain one immutable numpy buffer while the GUI thread paints its QImage view.
        if not frame.flags.c_contiguous:
            frame = frame.copy()
        h, w = frame.shape[:2]
        self.frame_size=(w,h)
        self.image = QImage(frame.data, w, h, frame.strides[0], QImage.Format_BGR888)
        self._frame = frame
        if w>self.preview_size[0] or h>self.preview_size[1]:
            self.image=self.image.scaled(*self.preview_size,Qt.KeepAspectRatio,Qt.FastTransformation)
            self._frame=None
        self.boxes = boxes or []
        self.repaint_views()

    def _diagnostic_summary(self):
        details = self.toolTip() or "Live stream"
        diag = self.diagnostic_text or "No active tracked persons"
        return f"Camera: {self.title}  •  {self.status.text()}  •  {details}\n{diag}"

    def repaint_views(self):
        self.viewport.update()
        if self.expanded is not None:
            self.expanded.update()
        if self.expanded_info is not None:
            self.expanded_info.setText(self._diagnostic_summary())

    def fullscreen(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{self.title} — Diagnostic View")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        bar.setContentsMargins(16, 5, 16, 5)
        bar.addWidget(QLabel(f"{self.title} (Diagnostic Fullscreen)"))
        bar.addStretch()
        close = _tool("close", "Close full screen (Esc)")
        close.clicked.connect(dialog.reject)
        bar.addWidget(close)
        layout.addLayout(bar)
        self.expanded = Viewport(self, diagnostic=True)
        layout.addWidget(self.expanded, 1)
        self.expanded_info = QLabel(self._diagnostic_summary())
        self.expanded_info.setTextFormat(Qt.PlainText)
        self.expanded_info.setWordWrap(True)
        self.expanded_info.setStyleSheet("background:#0f1e30;color:#c8d8eb;padding:8px 16px;font-size:12px;")
        layout.addWidget(self.expanded_info)
        dialog.showFullScreen()
        dialog.exec()
        self.expanded = None
        self.expanded_info = None
        dialog.deleteLater()
