"""Read-only review of local alerts, including the complete selected message."""
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .history_page import RecordsTable, card, filters, label_text, timestamp


class AlertsPage(QWidget):
    def __init__(self, db):
        super().__init__()
        self.db = db
        self.items = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        header = QHBoxLayout()
        header.addWidget(label_text("Alerts", "title"))
        header.addStretch()
        refresh = QPushButton("Refresh")
        header.addWidget(refresh)
        layout.addLayout(header)
        body = card(layout)
        bar = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search by session ID, alert or notes")
        self.search.setClearButtonEnabled(True)
        self.status = filters("All statuses", "ALERT", "REVIEW REQUIRED", "FAILED")
        self.total = label_text("")
        bar.addWidget(self.search, 1)
        bar.addWidget(self.status)
        bar.addStretch()
        bar.addWidget(self.total)
        body.addLayout(bar)
        self.table = RecordsTable([
            ("Time", "time", 180, "time"), ("Session ID", "session_id", 170, ""),
            ("Alert", "name", 0, ""), ("Status", "status", 158, "status"),
            ("Notes", "remarks", 0, ""),
        ], "No alerts to display.")
        body.addWidget(self.table, 1)
        self.notes = QPlainTextEdit(readOnly=True)
        self.notes.setMaximumHeight(100)
        self.notes.setStyleSheet("QPlainTextEdit { background: #172638; color:#dbe7f5; border: 1px solid #304258; border-radius: 8px; padding: 8px; }")
        body.addWidget(self.notes)
        refresh.clicked.connect(self.refresh)
        self.search.textChanged.connect(self._filter)
        self.status.currentIndexChanged.connect(self._filter)
        self.table.selectionModel().currentRowChanged.connect(self._details)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        self.items = self.db.alerts()
        self._filter()

    def _filter(self):
        term = self.search.text().strip().casefold()
        status = self.status.currentText() if self.status.currentIndex() else ""
        rows = [item for item in self.items if (not status or item["status"] == status)
                and any(term in (item[key] or "").casefold() for key in ("session_id", "name", "remarks"))]
        self.table.display(rows)
        self.total.setText(f"{len(rows):,} alert" + ("" if len(rows) == 1 else "s"))
        self._details()

    def _details(self):
        row = self.table.current_record()
        self.notes.setVisible(bool(row))
        if row:
            self.notes.setPlainText(f"{row['session_id']}   •   {timestamp(row['time'])}   •   {row['name']}\n"
                                    f"{row['remarks'] or 'No additional notes.'}")
