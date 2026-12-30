"""Readable historical violations and events over the existing audit tables."""
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLineEdit,
    QComboBox, QPushButton, QTableWidget, QTableWidgetItem, QDialog, QTextBrowser)


class ReportHistory(QWidget):
    def __init__(self, db, kind, open_evidence):
        super().__init__()
        self.db, self.kind, self.open_evidence = db, kind, open_evidence
        layout = QVBoxLayout(self)
        bar = QHBoxLayout(); layout.addLayout(bar)
        self.search = QLineEdit(); self.search.setPlaceholderText('Search records')
        self.from_date = QLineEdit(); self.from_date.setPlaceholderText('From YYYY-MM-DD')
        self.to_date = QLineEdit(); self.to_date.setPlaceholderText('Through YYYY-MM-DD')
        for widget in (self.search, self.from_date, self.to_date):
            bar.addWidget(widget); widget.textChanged.connect(self.refresh)
        self.status = QComboBox(); self.status.addItem('All statuses')
        if kind == 'violations':
            self.status.addItems(['OPEN', 'ACKNOWLEDGED', 'RESOLVED'])
            bar.addWidget(self.status); self.status.currentIndexChanged.connect(self.refresh)
        refresh = QPushButton('Refresh'); refresh.clicked.connect(self.refresh); bar.addWidget(refresh)
        details = QPushButton('View Details'); details.clicked.connect(self.detail); bar.addWidget(details)
        self.columns = (['Timestamp', 'Session ID', 'Person', 'Camera', 'Zone', 'Rule name',
                         'Trigger reason', 'Expected', 'Actual', 'Evidence', 'Status']
                        if kind == 'violations' else
                        ['Timestamp', 'Event type', 'Camera', 'Zone', 'Person', 'RFID', 'Session ID', 'Description'])
        self.grid = QTableWidget(0, len(self.columns))
        self.grid.setHorizontalHeaderLabels(self.columns)
        self.grid.setSelectionBehavior(QTableWidget.SelectRows)
        self.grid.setEditTriggers(QTableWidget.NoEditTriggers)
        self.grid.horizontalHeader().setStretchLastSection(True)
        self.grid.doubleClicked.connect(self.detail)
        layout.addWidget(self.grid)
        self.records = []
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        if self.kind == 'violations':
            sql = """SELECT v.*, COALESCE(rv.config,'{}') AS rule_config,
                COALESCE((SELECT l.session_id FROM monitoring_session_links l
                          WHERE l.kind='violation' AND l.record_id=v.id LIMIT 1),'') AS session_id,
                COALESCE((SELECT e.path FROM evidence_records e WHERE e.journey_id=v.journey_id
                          AND e.kind='violation' AND e.available=1 ORDER BY e.time DESC LIMIT 1),'') AS evidence
                FROM violations v LEFT JOIN rule_versions rv ON rv.rule_id=v.rule_id
                AND rv.version=v.rule_version ORDER BY v.time DESC LIMIT 1000"""
        else:
            sql = """SELECT t.*, COALESCE(j.zone_id,'') AS zone_id,
                COALESCE((SELECT l.session_id FROM monitoring_session_links l
                          WHERE l.kind='event' AND l.record_id=t.id LIMIT 1),'') AS session_id
                FROM tracking_events t LEFT JOIN journeys j ON j.id=t.journey_id
                ORDER BY t.time DESC LIMIT 1000"""
        with self.db.connect() as conn:
            rows = [dict(row) for row in conn.execute(sql)]
        search = self.search.text().casefold().strip()
        start, end = self.from_date.text().strip(), self.to_date.text().strip()
        result = []
        for row in rows:
            if start and row['time'][:10] < start or end and row['time'][:10] > end:
                continue
            if self.kind == 'violations':
                if self.status.currentIndex() and row['status'].upper() != self.status.currentText():
                    continue
                try: rule = json.loads(row['rule_config'])
                except (ValueError, TypeError): rule = {}
                values = [row['time'], row['session_id'], row['journey_id'], row['camera_id'],
                          row['zone_id'], rule.get('name') or row['rule_id'], row['remarks'],
                          row['expected'], row['actual'], row['evidence'], row['status']]
            else:
                try: payload = json.loads(row['payload'])
                except (ValueError, TypeError): payload = {}
                if not isinstance(payload, dict): payload = {'value': payload}
                values = [row['time'], row['event'], row['camera_id'], row['zone_id'],
                          row['journey_id'], payload.get('uid') or payload.get('epc') or '',
                          row['session_id'], json.dumps(payload, ensure_ascii=False)]
            if search and search not in ' '.join(str(v or '') for v in values).casefold():
                continue
            result.append((row, values))
        self.records = [row for row, _ in result]
        self.grid.setRowCount(len(result))
        for i, (_, values) in enumerate(result):
            for j, value in enumerate(values):
                item = QTableWidgetItem(str(value or ''))
                item.setData(Qt.UserRole, self.records[i]['id'])
                self.grid.setItem(i, j, item)

    def detail(self):
        index = self.grid.currentRow()
        if not 0 <= index < len(self.records): return
        record = self.records[index]
        dialog = QDialog(self); dialog.setWindowTitle('Violation details' if self.kind == 'violations' else 'Event details')
        dialog.resize(700, 500)
        layout = QVBoxLayout(dialog)
        browser = QTextBrowser(); browser.setPlainText(json.dumps(record, indent=2, ensure_ascii=False))
        layout.addWidget(browser)
        if record.get('evidence'):
            button = QPushButton('View Evidence')
            button.clicked.connect(lambda: self.open_evidence(record['evidence']))
            layout.addWidget(button)
        dialog.exec()
