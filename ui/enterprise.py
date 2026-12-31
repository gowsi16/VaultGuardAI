"""Configuration and audit pages for the individual monitoring pipeline."""
from copy import deepcopy
from datetime import datetime
import json
import sqlite3

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QComboBox, QCheckBox, QDoubleSpinBox, QDialog, QDialogButtonBox,
    QFormLayout, QTableWidget, QTableWidgetItem, QMessageBox, QTabWidget,
    QTextBrowser, QFileDialog, QScrollArea)

from database.enterprise import EnterpriseStore
from core.rules import FIELDS, TRIGGERS, ACTIONS, OPERATORS
from ui.roi_editor import Canvas


DEFINITIONS = {
    'zones': [('id', ''), ('name', ''), ('enabled', True), ('vault', False),
              ('zone_type', ('custom','vault_inside','vault_entrance','branch_entrance')),
              ('camera_id','@cameras'),
              ('occupancy_zone', ''), ('credential_window', 15.0)],
    'zone_transitions': [('id', ''), ('source', '@zones'), ('destination', '@zones'),
                         ('minimum', 0.0), ('maximum', 60.0), ('allowed', True)],
    'configured_cameras': [('id', '@cameras'), ('zone_id', '@zones'), ('counts_crossings', True)],
    'employees': [('id', ''), ('name', ''), ('photo', ''), ('designation', ''), ('branch_id', ''),
                  ('branch_name', ''), ('rfid', ''), ('zones', []), ('vault_access', False),
                  ('issued', ''), ('expires', ''), ('active', True), ('revoked', False), ('remarks', '')],
    'rfid_readers': [('id', ''), ('name', ''), ('type', ('cf81x', 'sdk', 'keyboard', 'serial', 'tcp', 'uhf')),
                     ('enabled', True), ('zone_id', '@zones'), ('camera_id', '@optional_cameras'),
                     ('manufacturer',''), ('model',''), ('sdk_location',''),
                     ('ip', ''), ('port', 0.0), ('serial_port', ''), ('baud_rate', 0.0),
                     ('presence_timeout',15.0), ('reconnect_seconds',3.0),
                     ('antenna', ''), ('timeout', 3.0), ('duplicate_seconds', 2.0),
                     ('strength_threshold', -999.0), ('association_seconds', 2.0)],
    'rules': [('id', ''), ('name', ''), ('description', ''), ('zone_id', '@zones'),
              ('camera_id', '@optional_cameras'), ('trigger', TRIGGERS), ('logic', ('AND', 'OR')),
              ('duration', 0.0), ('grace', 0.0), ('cooldown', 30.0),
              ('severity', ('Information', 'Warning', 'High', 'Critical')), ('evidence', True), ('enabled', True)],
}


def button(layout, title, callback):
    item = QPushButton(title)
    item.clicked.connect(callback)
    layout.addWidget(item)
    return item


class RecordDialog(QDialog):
    def __init__(self, table, store, cfg, value=None, parent=None):
        super().__init__(parent)
        self.table, self.store = table, store
        self.value = deepcopy(value or {})
        self.setWindowTitle(('Edit ' if value else 'Add ') + table.replace('_', ' '))
        self.resize(720, 650)
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        rows = QFormLayout(body)
        scroll.setWidget(body)
        layout.addWidget(scroll)
        self.fields = {}
        for key, default in DEFINITIONS[table]:
            val = self.value.get(key, default)
            if isinstance(default, tuple) or isinstance(default, str) and default.startswith('@'):
                field = QComboBox()
                if isinstance(default, tuple):
                    choices = default
                elif default == '@zones':
                    choices = [z['id'] for z in store.configs('zones')]
                else:
                    choices = ([''] if 'optional' in default else []) + list(cfg['cameras'])
                field.addItems(choices)
                if val in choices:
                    field.setCurrentText(val)
            elif isinstance(default, bool):
                field = QCheckBox(); field.setChecked(bool(val))
            elif isinstance(default, float):
                field = QDoubleSpinBox(); field.setRange(-999 if key == 'strength_threshold' else 0, 31536000)
                field.setValue(float(val))
            else:
                field = QLineEdit(','.join(val) if isinstance(val, list) else str(val))
                if key == 'zones':
                    field.setPlaceholderText('Comma-separated zone IDs: ' + ', '.join(z['id'] for z in store.configs('zones')))
                if key in ('issued', 'expires'):
                    field.setPlaceholderText('YYYY-MM-DD; empty means unrestricted')
                if key == 'photo':
                    field.setPlaceholderText('Local employee photograph path')
            if key == 'id' and value:
                field.setEnabled(False)
            self.fields[key] = field
            rows.addRow(key.replace('_', ' ').title(), field)
            if key == 'photo':
                browse = QPushButton('Choose employee photograph')
                browse.clicked.connect(self.choose_photo)
                rows.addRow(browse)
        if table == 'rules':
            self.conditions = QTableWidget(0, 3)
            self.conditions.setHorizontalHeaderLabels(['Field', 'Operator', 'Value'])
            rows.addRow('Conditions', self.conditions)
            add = QPushButton('Add condition'); add.clicked.connect(lambda: self.add_condition())
            rows.addRow(add)
            remove = QPushButton('Remove selected condition')
            remove.clicked.connect(lambda: self.conditions.removeRow(self.conditions.currentRow()))
            rows.addRow(remove)
            for condition in self.value.get('conditions', [dict(field='occupancy', operator='Greater than', value=2)]):
                self.add_condition(condition)
            self.actions = {}
            for action in ACTIONS:
                check = QCheckBox(action)
                check.setChecked(action in self.value.get('actions', ['violation', 'snapshot']))
                if action == 'video':
                    check.setText('video (up to 4 seconds of observed pre-event frames)')
                self.actions[action] = check
                rows.addRow('Action', check)
            schedule = self.value.get('schedule', {})
            self.start = QLineEdit(schedule.get('start', '00:00'))
            self.end = QLineEdit(schedule.get('end', '23:59:59'))
            self.days = QLineEdit(','.join(map(str, schedule.get('days', range(7)))))
            rows.addRow('Start time', self.start); rows.addRow('End time', self.end)
            rows.addRow('Weekdays (Mon=0)', self.days)
        self.error = QLabel(); self.error.setWordWrap(True); layout.addWidget(self.error)
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        actions.accepted.connect(self.save); actions.rejected.connect(self.reject)
        layout.addWidget(actions)

    def choose_photo(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Employee photograph', '', 'Images (*.jpg *.jpeg *.png)')
        if path: self.fields['photo'].setText(path)

    def add_condition(self, value=None):
        value = value or dict(field='occupancy', operator='Greater than', value=0)
        row = self.conditions.rowCount(); self.conditions.insertRow(row)
        field = QComboBox(); field.addItems(FIELDS); field.setCurrentText(value['field'])
        op = QComboBox(); op.addItems([*OPERATORS, 'Present', 'Missing', 'Inside ROI', 'Outside ROI']); op.setCurrentText(value['operator'])
        threshold = QLineEdit(json.dumps(value.get('value', 0)))
        for col, widget in enumerate((field, op, threshold)):
            self.conditions.setCellWidget(row, col, widget)

    def save(self):
        try:
            v = deepcopy(self.value)
            for key, field in self.fields.items():
                if isinstance(field, QCheckBox): value = field.isChecked()
                elif isinstance(field, QComboBox): value = field.currentText()
                elif isinstance(field, QDoubleSpinBox): value = field.value()
                else: value = field.text().strip()
                v[key] = [x.strip() for x in value.split(',') if x.strip()] if key == 'zones' else value
            if self.table == 'rules':
                v['conditions'] = []
                for row in range(self.conditions.rowCount()):
                    a, b, c = [self.conditions.cellWidget(row, col) for col in range(3)]
                    try: value = json.loads(c.text())
                    except ValueError: value = c.text()
                    v['conditions'].append(dict(field=a.currentText(), operator=b.currentText(), value=value))
                v['actions'] = [k for k, field in self.actions.items() if field.isChecked()]
                v['schedule'] = dict(start=self.start.text(), end=self.end.text(), days=[int(d) for d in self.days.text().split(',')])
            self.store.save(self.table, v)
            self.accept()
        except (ValueError, KeyError, sqlite3.Error) as exc:
            self.error.setText(str(exc))


class ConfigPage(QWidget):
    changed = Signal()
    history_requested = Signal(str)

    def __init__(self, table, store, cfg):
        super().__init__()
        self.table, self.store, self.cfg = table, store, cfg
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(table.replace('_', ' ').title(), objectName='title'))
        self.counts = QLabel()
        if table == 'rules':
            self.counts.setObjectName('subtitle')
            layout.addWidget(self.counts)
        self.search = QLineEdit(); self.search.setPlaceholderText('Search configuration')
        self.search.textChanged.connect(self.refresh); layout.addWidget(self.search)
        toolbar = QHBoxLayout()
        button(toolbar, 'Add', lambda: self.edit(False))
        button(toolbar, 'Edit', lambda: self.edit(True))
        button(toolbar, 'Disable / revoke', self.disable)
        button(toolbar, 'Refresh', self.refresh)
        if table=='rules':
            button(toolbar,'Test rule',self.test_rule)
            button(toolbar,'Restore version',self.rollback_rule)
            button(toolbar,'Restore default',self.default_rule)
        if table=='zones':button(toolbar,'Remove (archive)',self.archive)
        if table == 'employees':
            button(toolbar, 'Register latest RFID scan', self.register_scan)
            button(toolbar, 'Visit history', lambda: self.history_requested.emit(self.selected()['id']) if self.selected() else None)
        layout.addLayout(toolbar)
        self.grid = QTableWidget(); self.grid.setSelectionBehavior(QTableWidget.SelectRows)
        self.grid.setEditTriggers(QTableWidget.NoEditTriggers)
        self.grid.doubleClicked.connect(lambda: self.edit(True))
        layout.addWidget(self.grid)
        self.refresh()

    def selected(self):
        index = self.grid.currentRow()
        return self.records[index] if 0 <= index < len(self.records) else None

    def refresh(self):
        self.records = [v for v in self.store.configs(self.table) if self.search.text().lower() in json.dumps(v).lower()]
        if self.table == 'rules':
            all_rules = self.store.configs('rules')
            primary = [r for r in all_rules if r.get('primary', False)]
            enabled = [r for r in primary if r.get('enabled', False)]
            assignments = sum(bool(r.get('zone_id')) for r in primary if r.get('enabled', False))
            unavailable = [r for r in all_rules if str(r.get('availability','')).startswith('Unavailable')]
            definitions = len({r.get('name') for r in primary})
            self.counts.setText(f"Rule definitions: {definitions}   Enabled rules: {len(enabled)}   Zone assignments: {assignments}   Unavailable rules: {len(unavailable)}")
        keys = [key for key, _ in DEFINITIONS[self.table]]
        self.grid.setColumnCount(len(keys)); self.grid.setHorizontalHeaderLabels(keys)
        self.grid.setRowCount(len(self.records))
        for row, value in enumerate(self.records):
            for col, key in enumerate(keys):
                self.grid.setItem(row, col, QTableWidgetItem(str(value.get(key, ''))))
        self.grid.resizeColumnsToContents()

    def edit(self, existing):
        value = self.selected() if existing else None
        if existing and not value: return
        dialog = RecordDialog(self.table, self.store, self.cfg, value, self)
        if dialog.exec():
            self.refresh(); self.changed.emit()

    def disable(self):
        value = self.selected()
        if not value: return
        if self.table in ('configured_cameras', 'zone_transitions'):
            QMessageBox.information(self, 'Configuration', 'Edit the assignment or allowed movement. Camera sources can be disabled in Camera Configuration.')
            return
        value['active' if self.table == 'employees' else 'enabled'] = False
        if self.table == 'employees': value['revoked'] = True
        self.store.save(self.table, value); self.refresh(); self.changed.emit()

    def register_scan(self):
        reads = self.store.rows('rfid_reads', 1)
        if not reads:
            QMessageBox.information(self, 'Register RFID', 'Scan a card using RFID Management first.'); return
        if (datetime.now().astimezone()-datetime.fromisoformat(reads[0]['time'])).total_seconds() > 30:
            QMessageBox.information(self, 'Register RFID', 'The most recent scan is older than 30 seconds. Scan again.'); return
        dialog = RecordDialog('employees', self.store, self.cfg, self.selected(), self)
        dialog.fields['rfid'].setText(reads[0]['uid'])
        if dialog.exec(): self.refresh(); self.changed.emit()

    def archive(self):
        value=self.selected()
        if not value:return
        value.update(enabled=False,archived=True)
        self.store.save('zones',value);self.refresh();self.changed.emit()

    def test_rule(self):
        value=self.selected()
        if not value:return
        from core.rules import RuleEngine
        dialog=QDialog(self);dialog.setWindowTitle('Rule preview — no alerts or evidence written')
        layout=QVBoxLayout(dialog);form=QFormLayout();layout.addLayout(form);fields={}
        for condition in value['conditions']:
            key=condition['field']
            if key in fields:continue
            field=QLineEdit(json.dumps(condition.get('value',True)));fields[key]=field
            form.addRow(key.replace('_',' ').title(),field)
        result=QLabel();layout.addWidget(result)
        def evaluate():
            try:
                context={key:json.loads(field.text()) for key,field in fields.items()}
                matched=RuleEngine(self.store).test(value,context,datetime.now().astimezone())
                result.setText(('Condition matches' if matched else 'Condition does not match')+'; duration/grace apply during live monitoring.')
            except ValueError:result.setText('Enter a number, true, false, or null for unavailable.')
        test=QPushButton('Evaluate condition');test.clicked.connect(evaluate);layout.addWidget(test)
        dialog.exec()

    def rollback_rule(self):
        from PySide6.QtWidgets import QInputDialog
        value=self.selected()
        if not value:return
        version,ok=QInputDialog.getInt(self,'Restore rule version','Previous version:',1,1,value.get('version',1))
        if ok:
            try:self.store.rollback_rule(value['id'],version);self.refresh();self.changed.emit()
            except ValueError as exc:QMessageBox.warning(self,'Rule version',str(exc))

    def default_rule(self):
        from core.rules import phase2_rules,default_rules
        value=self.selected()
        if not value:return
        zone=next(z for z in self.store.configs('zones') if z['id']==value['zone_id'])
        choices=phase2_rules(zone) if value['id'].startswith('phase2-') else default_rules(zone['id'])
        template=next((r for r in choices if r['id']==value['id']),None)
        if template:self.store.save('rules',template);self.refresh();self.changed.emit()


class RegionsPage(QWidget):
    changed = Signal()
    preview_requested = Signal(str)
    KINDS = ('detection', 'approach', 'rfid', 'presentation', 'outside', 'transition', 'inside', 'line', 'restricted', 'exclusion', 'entry_line', 'exit_line', 'direction')

    def __init__(self, store, cfg):
        super().__init__()
        self.store, self.cfg = store, cfg
        self._loaded_camera = None
        self._camera_statuses = {}
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.camera = QComboBox(); self.camera.addItems(cfg['cameras']); row.addWidget(self.camera)
        self.kind = QComboBox(); self.kind.addItems(self.KINDS); row.addWidget(self.kind)
        button(row, 'Redraw', self.redraw); button(row, 'Reset to saved', self.load); button(row, 'Save region', self.save)
        button(row, 'Delete region', self.delete)
        layout.addLayout(row)
        self.canvas = Canvas(dict(entrance=[], ignored=[]))
        layout.addWidget(self.canvas, 1)
        hint = QLabel('Click to draw; drag vertices to resize; Shift-drag to move a shape; right-click to remove a vertex. Directed lines trigger from their negative side to their positive side (right-facing horizontal arrow: top to bottom).')
        hint.setWordWrap(True); layout.addWidget(hint)
        self.camera.currentTextChanged.connect(self.load); self.kind.currentTextChanged.connect(self.load)
        self.load()

    def showEvent(self, event):
        super().showEvent(event)
        cam = self.camera.currentText()
        if cam:
            self.preview_requested.emit(cam)

    def sync_cameras(self, cfg):
        self.cfg = cfg
        current = self.camera.currentText()
        names = list(cfg.get('cameras', {}))
        self.camera.blockSignals(True)
        self.camera.clear()
        self.camera.addItems(names)
        if current in names:
            self.camera.setCurrentText(current)
        elif names:
            self.camera.setCurrentIndex(0)
        self.camera.blockSignals(False)
        self.load()

    def set_camera_status(self, name, status, details=""):
        self._camera_statuses[name] = (status, details)
        if name == self.camera.currentText():
            self.canvas.set_status(status, details)

    def load(self):
        cam = self.camera.currentText()
        changed_camera = cam != self._loaded_camera
        self._loaded_camera = cam
        line = self.kind.currentText() in ('entry_line', 'exit_line', 'direction', 'line')
        key = 'line' if line else 'entrance'
        value = next((v for v in self.store.configs('detection_regions') if v['id'] == self.identity()), None)
        self.canvas.shapes = {key: deepcopy(value['points']) if value else [], 'ignored': []}
        self.canvas.selected = key; self.canvas.dragging = None; self.canvas.moving = None
        if changed_camera:
            self.canvas.set_frame(None)
            status, details = self._camera_statuses.get(cam, ("", ""))
            if status:
                self.canvas.set_status(status, details)
            if cam:
                self.preview_requested.emit(cam)
        self.canvas.update()

    def identity(self):
        return self.camera.currentText() + '-' + self.kind.currentText()

    def redraw(self):
        self.canvas.points(self.canvas.selected).clear(); self.canvas.update()

    def save(self):
        try:
            self.store.save('detection_regions', dict(id=self.identity(), camera_id=self.camera.currentText(),
                            kind=self.kind.currentText(), points=self.canvas.points(self.canvas.selected)))
            self.changed.emit()
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, 'Region', str(exc))

    def delete(self):
        with self.store.db.connect() as db:
            db.execute('DELETE FROM detection_regions WHERE id=?', (self.identity(),))
        self.store.db.audit('REGION_DELETED', self.identity()); self.load(); self.changed.emit()


class AuditPage(QWidget):
    export_requested = Signal(str, str, str)
    association_requested = Signal(str, str, str)
    merge_requested = Signal(str, str, str)
    exit_requested = Signal(str, str, str)

    def __init__(self, store, table, open_evidence):
        super().__init__()
        self.store, self.table, self.open_evidence = store, table, open_evidence
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(table.replace('_', ' ').title(), objectName='title'))
        self.search = QLineEdit(); self.search.setPlaceholderText('Filter displayed records by any column (latest 1000)')
        self.search.textChanged.connect(self.refresh); layout.addWidget(self.search)
        row = QHBoxLayout(); layout.addLayout(row)
        self.filters = {}
        if table == 'visits':
            filters = QHBoxLayout(); layout.addLayout(filters)
            for key, hint in [('start','From YYYY-MM-DD'), ('end','To YYYY-MM-DD'), ('zone','Zone ID'),
                              ('compliance','COMPLIANT / NON_COMPLIANT / REVIEW_REQUIRED / INCOMPLETE'),
                              ('minimum','Minimum dwell (s)'), ('maximum','Maximum dwell (s)'), ('violation','Violation name')]:
                field = QLineEdit(); field.setPlaceholderText(hint); field.setToolTip(hint)
                field.textChanged.connect(self.refresh); self.filters[key] = field; filters.addWidget(field)
        button(row, 'Refresh', self.refresh)
        if table == 'violations':
            button(row, 'Acknowledge', lambda: self.resolve(False))
            button(row, 'Resolve', lambda: self.resolve(True))
        if table in ('visits', 'journeys'):
            button(row, 'Open journey', self.detail)
            button(row, 'PDF report', lambda: self.export('pdf'))
            button(row, 'CSV export', lambda: self.export('csv'))
        if table == 'visits':
            button(row, 'Resolve observed exit', self.resolve_exit)
        if table == 'journeys':
            button(row, 'Correct credential association', self.associate)
            button(row, 'Resolve cross-camera journey', self.merge)
        self.grid = QTableWidget(); self.grid.setSelectionBehavior(QTableWidget.SelectRows)
        self.grid.setEditTriggers(QTableWidget.NoEditTriggers)
        self.grid.doubleClicked.connect(self.detail)
        layout.addWidget(self.grid)
        self.timer = QTimer(self); self.timer.setInterval(2000)
        self.timer.timeout.connect(lambda: self.refresh() if self.isVisible() else None)
        self.timer.start(); self.refresh()

    def selected(self):
        i = self.grid.currentRow()
        return self.records[i] if 0 <= i < len(self.records) else None

    def refresh(self):
        selected = self.selected() if hasattr(self, 'records') else None
        try:
            if self.table == 'visits':
                self.records = self.store.visit_history(self.search.text(), **{k:f.text().strip() for k,f in self.filters.items()})
            else:
                self.records = [r for r in self.store.rows(self.table) if self.search.text().lower() in json.dumps(r).lower()]
        except ValueError:
            return
        keys = list(self.records[0]) if self.records else []
        self.grid.setColumnCount(len(keys)); self.grid.setHorizontalHeaderLabels(keys)
        self.grid.setRowCount(len(self.records))
        for row, record in enumerate(self.records):
            for col, key in enumerate(keys):
                self.grid.setItem(row, col, QTableWidgetItem(str(record[key] if record[key] is not None else '')))
            if selected and record['id'] == selected['id']: self.grid.selectRow(row)
        self.grid.resizeColumnsToContents()

    def resolve(self, resolved):
        from PySide6.QtWidgets import QInputDialog
        selected = self.selected()
        if not selected: return
        remarks, ok = QInputDialog.getText(self, 'Audit remarks', 'Resolution / acknowledgement remarks:')
        if ok and remarks.strip():
            import getpass
            self.store.resolve(selected['id'], remarks, getpass.getuser(), resolved); self.refresh()

    def associate(self):
        from PySide6.QtWidgets import QInputDialog
        selected = self.selected()
        if not selected: return
        uid, ok = QInputDialog.getText(self, 'Credential correction', 'RFID UID/EPC:')
        if not ok: return
        reason, ok = QInputDialog.getText(self, 'Audit reason', 'Evidence and reason for this correction:')
        if ok and reason.strip(): self.association_requested.emit(selected['id'], uid, reason)

    def merge(self):
        from PySide6.QtWidgets import QInputDialog
        selected = self.selected()
        if not selected: return
        target, ok = QInputDialog.getText(self, 'Cross-camera resolution', 'Later journey ID to merge into selected journey:')
        if not ok: return
        reason, ok = QInputDialog.getText(self, 'Audit reason', 'Evidence supporting this association:')
        if ok and reason.strip(): self.merge_requested.emit(selected['id'], target, reason)

    def resolve_exit(self):
        from PySide6.QtWidgets import QInputDialog
        selected = self.selected()
        if not selected: return
        event, ok = QInputDialog.getText(self, 'Resolve observed exit', 'Unresolved exit event ID (from the journey timeline):')
        if not ok: return
        reason, ok = QInputDialog.getText(self, 'Audit reason', 'Evidence linking this observed exit to the selected visit:')
        if ok and reason.strip(): self.exit_requested.emit(selected['id'], event, reason)

    def export(self, kind):
        selected = self.selected()
        if not selected: return
        path, _ = QFileDialog.getSaveFileName(self, 'Export', selected['id'] + '.' + kind, f'{kind.upper()} (*.{kind})')
        if path: self.export_requested.emit(kind, selected['id'], path)

    def detail(self):
        selected = self.selected()
        if not selected: return
        from html import escape
        jid = selected.get('journey_id') or (selected['id'] if self.table == 'journeys' else None)
        dialog = QDialog(self); dialog.setWindowTitle('Journey / audit record'); dialog.resize(900, 650)
        layout = QVBoxLayout(dialog); text = QTextBrowser(); layout.addWidget(text)
        text.setOpenLinks(False)
        text.anchorClicked.connect(lambda url: self.open_evidence(url.toString()))
        sections = [('Record', [selected])]
        if jid:
            with self.store.db.connect() as db:
                for table in ('tracking_events', 'visits', 'credential_associations', 'rule_evaluations', 'violations', 'evidence_records'):
                    sections.append((table, [dict(r) for r in db.execute(f'SELECT * FROM {table} WHERE journey_id=? ORDER BY rowid', (jid,))]))
        html = ''
        for title, records in sections:
            html += '<h3>' + escape(title) + '</h3>'
            for record in records:
                html += '<pre>' + escape(json.dumps(record, indent=2)) + '</pre>'
                if record.get('path') and record.get('available'):
                    html += '<a href="' + escape(record['path'], quote=True) + '">Open evidence</a>'
        text.setHtml(html); dialog.exec()


class RFIDPage(QWidget):
    injected = Signal(str, str)
    changed = Signal()

    def __init__(self, store, cfg, open_evidence):
        super().__init__()
        layout = QVBoxLayout(self)
        self.config = ConfigPage('rfid_readers', store, cfg); self.config.changed.connect(self.changed)
        layout.addWidget(self.config, 2)
        row = QHBoxLayout(); layout.addLayout(row)
        self.reader = QComboBox(); row.addWidget(self.reader)
        self.uid = QLineEdit(); self.uid.setPlaceholderText('Physical keyboard-wedge UID/EPC'); row.addWidget(self.uid)
        button(row, 'Submit read', self.submit)
        self.uid.returnPressed.connect(self.submit)
        button(row, 'Register Tag', self.register_tag)
        self.status = QLabel('Physical reader SDK adapter required unless using a keyboard-wedge reader.')
        layout.addWidget(self.status)
        self.reads = AuditPage(store, 'rfid_reads', open_evidence); layout.addWidget(self.reads, 2)
        self.config.changed.connect(self.refresh); self.refresh()

    def register_tag(self):
        from PySide6.QtWidgets import QInputDialog
        uid, ok = QInputDialog.getText(self,'Register Tag','Tag UID/EPC:',text=self.uid.text())
        if not ok: return
        label, ok = QInputDialog.getText(self,'Register Tag','Optional label:')
        if not ok: return
        try:
            self.config.store.register_tag(uid,label)
            self.status.setText('Tag registered. Registration does not create a physical entry.')
        except ValueError as exc:
            self.status.setText(str(exc))

    def refresh(self):
        current = self.reader.currentText(); self.reader.clear()
        self.reader.addItems([r['id'] for r in self.config.store.configs('rfid_readers')])
        self.reader.setCurrentText(current)

    def submit(self):
        if self.reader.currentText() and self.uid.text().strip():
            self.injected.emit(self.reader.currentText(), self.uid.text().strip()); self.uid.clear()


class HealthPage(QWidget):
    refresh_requested = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        heading = QHBoxLayout()
        heading.addWidget(QLabel('System Health', objectName='title'))
        heading.addStretch()
        self.updated = QLabel('Last Updated: Waiting for first refresh')
        heading.addWidget(self.updated)
        self.refresh_button = QPushButton('Refresh')
        self.refresh_button.clicked.connect(lambda: self.refresh_requested.emit())
        heading.addWidget(self.refresh_button)
        layout.addLayout(heading)
        self.details = QTextBrowser()
        self.details.setPlainText('Collecting system health...')
        layout.addWidget(self.details, 1)

    def set_report(self, values, updated):
        self.updated.setText('Last Updated: ' + updated)
        lines = []
        for name, value in values.items():
            if isinstance(value, dict):
                lines.append(name.replace('_', ' ').title() + ':')
                lines.extend('  ' + str(key) + ': ' + str(item) for key, item in value.items())
            else:
                lines.append(name.replace('_', ' ').title() + ': ' + str(value))
        self.details.setPlainText('\n'.join(lines))

    def toPlainText(self):
        return self.details.toPlainText()


class EnterprisePages:
    def __init__(self, window):
        self.store = EnterpriseStore(window.db); self.store.seed(window.cfg)
        self.people = AuditPage(self.store, 'journeys', window.open_evidence)
        self.employees = ConfigPage('employees', self.store, window.cfg)
        self.rfid = RFIDPage(self.store, window.cfg, window.open_evidence)
        self.zones = QTabWidget()
        self.config_pages = [self.employees, self.rfid.config]
        for table, title in [('zones', 'Zones'), ('configured_cameras', 'Camera assignments'), ('zone_transitions', 'Allowed movements')]:
            page = ConfigPage(table, self.store, window.cfg); self.config_pages.append(page); self.zones.addTab(page, title)
        self.regions = RegionsPage(self.store, window.cfg); self.zones.addTab(self.regions, 'Detection regions')
        self.rules = ConfigPage('rules', self.store, window.cfg); self.config_pages.append(self.rules)
        self.alerts = AuditPage(self.store, 'violations', window.open_evidence)
        self.audit = QTabWidget()
        self.visits = AuditPage(self.store, 'visits', window.open_evidence); self.audit.addTab(self.visits, 'Individual visits / reports')
        self.audit.addTab(AuditPage(self.store, 'audit_logs', window.open_evidence), 'Configuration audit')
        self.audit.addTab(AuditPage(self.store, 'rule_evaluations', window.open_evidence), 'Rule evaluations')
        self.pages = [self.people, self.employees, self.rfid, self.zones, self.rules, self.alerts, self.audit]
        self.overview = Overview(self.people)
        self.pages.append(self.overview)
        self.health = HealthPage()
        self.pages.append(self.health)


class Overview(QWidget):
    def __init__(self, people_page):
        super().__init__()
        self.people_page = people_page
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Individual monitoring dashboard', objectName='title'))
        layout.addWidget(QLabel('RFID names describe associated credential holders; personal identity is not biometrically confirmed.'))
        self.metrics = QLabel('Waiting for monitoring observations'); self.metrics.setWordWrap(True)
        layout.addWidget(self.metrics)
        self.people = QTableWidget(); self.people.setEditTriggers(QTableWidget.NoEditTriggers)
        self.people.setSelectionBehavior(QTableWidget.SelectRows)
        self.people.doubleClicked.connect(self.detail); layout.addWidget(self.people, 2)
        self.timeline = QTextBrowser(); layout.addWidget(self.timeline, 1)
        self.records = []

    def update_state(self, state):
        from html import escape
        self.metrics.setText('   |   '.join(f'{label}: {state[key]}' for key,label in
            [('total','Detected today'), ('occupancy','Vault occupancy'), ('approaching','Approaching'),
             ('verified','Credential associated'), ('unverified','Unverified'), ('violations','Active violations'),
             ('cameras','Online cameras'), ('readers','Ready readers')]))
        self.records = state['people']; keys = list(self.records[0]) if self.records else []
        self.people.setColumnCount(len(keys)); self.people.setHorizontalHeaderLabels(keys); self.people.setRowCount(len(self.records))
        for row,p in enumerate(self.records):
            for col,key in enumerate(keys): self.people.setItem(row,col,QTableWidgetItem(str(p[key])))
        self.people.resizeColumnsToContents()
        self.timeline.setHtml('<br>'.join(escape(f"{e['time']} — {e['journey_id'] or ''} — {e['event']}") for e in state['events']))

    def detail(self):
        row = self.people.currentRow()
        if row < 0: return
        self.people_page.search.setText(self.records[row]['journey'])
        self.people_page.refresh()
        if self.people_page.records:
            self.people_page.grid.selectRow(0); self.people_page.detail()
