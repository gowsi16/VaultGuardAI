"""Compact, append-only activity log. A forecast at the end is never saved as an event."""
from datetime import datetime

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QStyledItemDelegate, QVBoxLayout,
)

from ui.icons import icon

STATUS = {
    "DONE": ("#0a805c", "#ddf7ed"),
    "IN PROGRESS": ("#1d5ad2", "#eaf2ff"),
    "PENDING": ("#647387", "#eff3f7"),
    "SKIPPED": ("#b5520d", "#fff0db"),
    "FAILED": ("#c33039", "#fee8e9"),
    "INCOMPLETE": ("#b5520d", "#fff0db"),
    "UNAVAILABLE": ("#647387", "#eff3f7"),
    "ALERT": ("#c33039", "#fee8e9"),
    "REVIEW REQUIRED": ("#8236b6", "#f4ebff"),
    "CANCELLED": ("#647387", "#eff3f7"),
}


def clock(iso):
    return datetime.fromisoformat(iso).strftime("%H:%M:%S") if iso else "--:--:--"


def heading(title, name):
    row = QHBoxLayout()
    row.setSpacing(8)
    symbol = QLabel()
    symbol.setPixmap(icon(name, "#316de2", 18).pixmap(18))
    row.addWidget(symbol)
    label = QLabel(title)
    label.setStyleSheet("font-size:14px; font-weight:650; color:#e0ebf8;")
    row.addWidget(label)
    row.addStretch()
    return row


class EventDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(300, 32)

    def paint(self, painter, option, index):
        event = index.data(Qt.UserRole)
        time, name, status = clock(event.get("time")), event["name"], event["status"]
        fg, bg = STATUS.get(status, STATUS["PENDING"])
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setClipRect(option.rect)
        rect = option.rect.adjusted(2, 0, -4, 0)
        x, y = rect.x() + 69, rect.center().y()
        painter.setPen(QPen(QColor("#dce5ef"), 2))
        painter.drawLine(x, rect.top() if index.row() else y, x,
                         rect.bottom() if index.row() + 1 < index.model().rowCount() else y)
        painter.setPen(QPen(QColor("white"), 3))
        painter.setBrush(QColor(fg if status != "PENDING" else "#bfcbdc"))
        painter.drawEllipse(x - 6, y - 6, 12, 12)

        font = option.font
        font.setPixelSize(10)
        font.setBold(True)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(status) + 18
        tag = QRect(rect.right() - width, y - 10, width, 20)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(tag, 7, 7)
        painter.setPen(QColor(fg))
        painter.drawText(tag, Qt.AlignCenter, status)
        font.setBold(False)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor("#66778e"))
        align = Qt.AlignLeft | Qt.AlignVCenter
        painter.drawText(rect, align, time)
        painter.setPen(QColor("#c9daef" if event.get("time") else "#60748a"))
        title = rect.adjusted(86, 0, -width - 8, 0)
        painter.drawText(title, align, painter.fontMetrics().elidedText(name, Qt.ElideRight, title.width()))
        painter.restore()


class Timeline(QFrame):
    def __init__(self, open_evidence):
        super().__init__()
        self.setObjectName("card")
        self.open_evidence = open_evidence
        self.sid = None
        self.count = 0
        self.forecast = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 12, 11, 8)
        layout.setSpacing(5)
        row = heading("Live activity timeline", "activity")
        self.total = QLabel("0 events")
        self.total.setStyleSheet("font-size:12px; color:#61728b;")
        row.addWidget(self.total)
        layout.addLayout(row)
        self.feed = QListWidget()
        self.feed.setItemDelegate(EventDelegate(self.feed))
        self.feed.setUniformItemSizes(True)
        self.feed.setSelectionMode(QAbstractItemView.NoSelection)
        self.feed.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.feed.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.feed.setStyleSheet("QListWidget { border:none; background:transparent; }")
        self.feed.itemDoubleClicked.connect(self._evidence)
        self.feed.setMinimumHeight(48)
        layout.addWidget(self.feed, 1)
        self.empty = QLabel("Session events will appear here")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet("color:#70839a;")
        layout.addWidget(self.empty, 1)
        self.feed.hide()

    def _evidence(self, item):
        path = item.data(Qt.UserRole).get("evidence")
        if path:
            self.open_evidence(path)

    def _append(self, event):
        item = QListWidgetItem()
        item.setData(Qt.UserRole, event)
        subtitle = [event["name"],
                    "Person: " + str(event["person"]) if event.get("person") else "",
                    "Camera: " + str(event["camera"]) if event.get("camera") else "",
                    event.get("remarks")]
        if event.get("evidence"):
            subtitle.append("Double-click for evidence")
        item.setToolTip("\n".join(filter(None, subtitle)))
        item.setData(Qt.AccessibleTextRole, f"{clock(event.get('time'))} {event['name']} {event['status']}")
        self.feed.addItem(item)

    def update_session(self, session):
        events = session.get("events", [])
        sid = session.get("id")
        if sid != self.sid or len(events) < self.count:
            self.feed.clear()
            self.count = 0
            self.sid = sid
            self.forecast = []
        self.feed.setVisible(bool(sid))
        self.empty.setVisible(not sid)
        forecast = []
        if sid and session.get("status", "ACTIVE") == "ACTIVE":
            progress = "IN PROGRESS" if session["entries"] else "PENDING"
            empty = session["entries"] and session["entries"] == session["exits"]
            if not empty:
                forecast.append(("Vault monitoring", progress))
            forecast.append(("Exit confirmation", "IN PROGRESS" if empty else "PENDING"))
            forecast.append(("Session closure", "PENDING"))
        if self.count == len(events) and forecast == self.forecast:
            if not sid:
                self.total.setText("0 events")
            return
        bar = self.feed.verticalScrollBar()
        follow = not self.count or bar.value() >= bar.maximum() - 2
        for _ in self.forecast:
            self.feed.takeItem(self.feed.count() - 1)
        for event in events[self.count:]:
            self._append(event)
        self.count = len(events)
        self.total.setText(f"{self.count} event" + ("" if self.count == 1 else "s"))
        self.forecast = forecast
        for name, status in forecast:
            self._append(dict(name=name, status=status))
        if follow:
            self.feed.scrollToBottom()
