"""Stored evidence grouped for review without duplicating capture services."""
from collections import defaultdict

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QTabWidget, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QTableWidget, QTableWidgetItem)


class EvidenceBrowser(QTabWidget):
    CATEGORIES = (
        ('Entry & Exit', ('entry', 'exit', 'zone_entry', 'zone_exit')),
        ('Face Snapshots', ('face',)),
        ('ID Card Snapshots', ('card', 'card_candidate', 'person_with_card')),
        ('Violation Evidence', ('violation',)),
        ('Recordings', ('video',)),
    )

    def __init__(self, db, open_evidence):
        super().__init__()
        self.db, self.open_evidence = db, open_evidence
        self.tables = {}
        self.searches = {}
        for title, _ in self.CATEGORIES:
            page = QWidget(); layout = QVBoxLayout(page)
            bar = QHBoxLayout(); layout.addLayout(bar)
            search = QLineEdit(); search.setPlaceholderText('Search session, camera, person or evidence type')
            search.textChanged.connect(lambda _=None, category=title: self.refresh_category(category))
            bar.addWidget(search, 1)
            refresh = QPushButton('Refresh'); refresh.clicked.connect(lambda _=False, category=title: self.refresh_category(category))
            bar.addWidget(refresh)
            table = QTableWidget(0, 7)
            table.setHorizontalHeaderLabels(['Captured', 'Session ID', 'Camera', 'Type', 'Person', 'Sample', 'Path'])
            table.setSelectionBehavior(QTableWidget.SelectRows)
            table.setEditTriggers(QTableWidget.NoEditTriggers)
            table.horizontalHeader().setStretchLastSection(True)
            table.doubleClicked.connect(lambda _=None, category=title: self.open_selected(category))
            layout.addWidget(table, 1)
            open_button = QPushButton('Open selected evidence')
            open_button.clicked.connect(lambda _=False, category=title: self.open_selected(category))
            layout.addWidget(open_button)
            self.tables[title] = table; self.searches[title] = search
            self.addTab(page, title)
        self.currentChanged.connect(lambda _: self.refresh_category(self.tabText(self.currentIndex())))
        self.refresh_category('Entry & Exit')

    def _records(self, title):
        with self.db.connect() as conn:
            rows = [dict(row) for row in conn.execute("""
                SELECT e.time, e.kind, e.path, e.journey_id AS person,
                       COALESCE(v.camera_id, s.camera_id, '') AS camera,
                       COALESCE((SELECT l.session_id FROM monitoring_session_links l
                                 WHERE l.kind='evidence' AND l.record_id=e.id LIMIT 1), '') AS session_id,
                       COALESCE(s.score, 0) AS score
                FROM evidence_records e
                LEFT JOIN visits v ON v.id=e.visit_id
                LEFT JOIN evidence_samples s ON s.evidence_id=e.id
                WHERE e.available=1 ORDER BY e.time DESC LIMIT 3000
            """)]
            if title in ('Face Snapshots', 'ID Card Snapshots'):
                rows += [dict(time=r['captured'], kind=r['kind'], path=r['path'], person=r['person_id'],
                              camera='', session_id=r['session_id'], score=0)
                         for r in conn.execute('SELECT * FROM captures ORDER BY captured DESC LIMIT 1000')]
            if title == 'Entry & Exit':
                rows += [dict(time=r['time'], kind=r['direction'].lower(), path=r['evidence'],
                              person=str(r['track'] or ''), camera='', session_id=r['session_id'], score=0)
                         for r in conn.execute("SELECT time,direction,evidence,track,session_id FROM entry_exit_events WHERE evidence IS NOT NULL AND evidence<>'' ORDER BY time DESC LIMIT 1000")]
            if title == 'Recordings':
                rows += [dict(time=r['start'], kind='recording', path=r['path'], person='',
                              camera=r['camera_id'], session_id=r['session_id'] or '', score=0)
                         for r in conn.execute('SELECT * FROM recordings ORDER BY start DESC LIMIT 1000')]
        kinds = next(kinds for name, kinds in self.CATEGORIES if name == title)
        selected = [row for row in rows if row['kind'] in kinds or title == 'Recordings' and row['kind'] == 'recording']
        selected.sort(key=lambda r: (-float(r['score'] or 0), r['time']), reverse=False)
        groups = defaultdict(int)
        seen_paths = defaultdict(set)
        result = []
        for row in selected:
            key = (row['session_id'], row['person'], row['kind'])
            if row['path'] in seen_paths[key]:
                continue
            if title != 'Recordings' and groups[key] >= 3:
                continue
            seen_paths[key].add(row['path'])
            groups[key] += 1
            row['sample'] = groups[key]
            result.append(row)
        return result

    def refresh_category(self, title):
        if title not in self.tables: return
        search = self.searches[title].text().casefold().strip()
        rows = [r for r in self._records(title) if search in ' '.join(str(r.get(key) or '') for key in
                ('session_id', 'camera', 'person', 'kind', 'path')).casefold()]
        table = self.tables[title]
        table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for column, value in enumerate((row['time'], row['session_id'], row['camera'], row['kind'],
                                            row['person'], str(row['sample']), row['path'])):
                item = QTableWidgetItem(str(value or ''))
                item.setData(Qt.UserRole, row['path'])
                table.setItem(row_index, column, item)

    def open_selected(self, title):
        table = self.tables[title]
        row = table.currentRow()
        if row >= 0:
            path = table.item(row, 6).data(Qt.UserRole)
            if path: self.open_evidence(path)
