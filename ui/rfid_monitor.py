"""Native Qt RFID operations page. Updated only from the GUI timer."""
import csv
import json
from datetime import datetime
from time import monotonic
from pathlib import Path
from services.rfid_bridge import BRIDGE

from PySide6.QtCore import Signal, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QLabel,
    QPushButton, QLineEdit, QComboBox, QCheckBox, QSpinBox, QDoubleSpinBox,
    QFormLayout, QTableWidget, QTableWidgetItem, QFileDialog, QApplication, QMessageBox, QScrollArea)


class RFIDMonitor(QWidget):
    requested = Signal(str, str)
    saved = Signal()

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.live_rows = {}
        self.total = 0
        self.connection = 'Disconnected'
        self.inventory = 'Stopped'
        self.last_read = 'Never'
        self.last_paint = 0
        self.retries = 0
        self.last_error = ''
        root = QVBoxLayout(self)
        root.addWidget(QLabel('RFID Monitor', objectName='title'))
        self.tabs = QTabWidget(); root.addWidget(self.tabs)
        live = QWidget(); layout = QVBoxLayout(live)
        self.summary = QLabel('Reader disconnected  |  Inventory stopped  |  0 tags  |  0 reads')
        layout.addWidget(self.summary)
        buttons = QHBoxLayout(); layout.addLayout(buttons)
        self.manual_buttons=[]
        for title, action in [('Connect','connect'),('Disconnect','disconnect'),('Start Inventory','start'),('Stop Inventory','stop')]:
            btn=QPushButton(title); btn.clicked.connect(lambda _=False, a=action: self.requested.emit(self.reader.currentText(),a)); buttons.addWidget(btn)
            self.manual_buttons.append(btn)
        self.owner_label=QLabel(''); layout.addWidget(self.owner_label)
        clear=QPushButton('Clear Display'); clear.clicked.connect(self.clear_display); buttons.addWidget(clear)
        self.table = self._table(['Tag EPC','Tag TID','Reader','Antenna','Zone','RSSI','First seen','Last seen','Read count','Presence'])
        layout.addWidget(self.table)
        self.tabs.addTab(live,'Live Monitor')

        cfg=QWidget(); form=QFormLayout(cfg)
        self.reader=QComboBox(); self.reader.currentTextChanged.connect(self.load_reader); form.addRow('Reader',self.reader)
        self.owned_readers=set()
        self.name=QLineEdit(); form.addRow('Reader name',self.name)
        self.model=QLineEdit('CF811'); form.addRow('Reader model',self.model)
        self.kind=QComboBox(); self.kind.addItems(['cf81x','keyboard']); form.addRow('Connection type',self.kind)
        self.ip=QLineEdit(); self.ip.setPlaceholderText('Example: 192.168.1.200'); form.addRow('IP address',self.ip)
        self.port=QSpinBox(); self.port.setRange(1,65535); self.port.setValue(2022); form.addRow('TCP port',self.port)
        self.reconnect=QDoubleSpinBox(); self.reconnect.setRange(.25,60); self.reconnect.setValue(3); form.addRow('Reconnect interval (s)',self.reconnect)
        self.timeout=QDoubleSpinBox(); self.timeout.setRange(1,30); self.timeout.setValue(3); form.addRow('Connection timeout (s)',self.timeout)
        self.enabled=QCheckBox(); form.addRow('Enabled',self.enabled)
        for title,action in [('Test Connection','connect'),('Save','save'),('Connect','connect'),('Disconnect','disconnect')]:
            btn=QPushButton(title); btn.clicked.connect(lambda _=False,a=action: self.save() if a=='save' else self.requested.emit(self.reader.currentText(),a)); form.addRow(btn)
            self.manual_buttons.append(btn)
        form.addRow(QLabel('CF81x SDK supports TCP Ethernet. COM and USB HID are not documented for this reader path.'))
        cfg_scroll=QScrollArea(); cfg_scroll.setWidgetResizable(True); cfg_scroll.setWidget(cfg)
        self.tabs.addTab(cfg_scroll,'Reader Configuration')

        antenna=QWidget(); al=QVBoxLayout(antenna)
        al.addWidget(QLabel('Ports 1–8 are supported. Stop inventory before applying RF power; hardware readback is required.'))
        self.ant_table=self._table(['Port','Enabled','Name','Zone','RSSI minimum','Presence timeout (s)','Power (dBm)']); al.addWidget(self.ant_table)
        self.ant_table.setRowCount(8)
        for row in range(8):
            for col,value in enumerate([str(row+1),'1' if row==0 else '0',f'Port {row+1}', 'vault-entrance' if row==0 else 'vault-room', '-120','15','26']):
                self.ant_table.setItem(row,col,QTableWidgetItem(value))
        save_ant=QPushButton('Save antenna mapping'); save_ant.clicked.connect(self.save); al.addWidget(save_ant)
        apply_power=QPushButton('Apply saved power to reader'); apply_power.clicked.connect(lambda: self.requested.emit(self.reader.currentText(),'power')); al.addWidget(apply_power)
        self.manual_buttons.extend([save_ant,apply_power])
        self.tabs.addTab(antenna,'Antenna Configuration')

        presence=QWidget(); pl=QVBoxLayout(presence)
        self.presence=self._table(['TID / EPC','Reader','Antenna','Zone','Last seen','Status']); pl.addWidget(self.presence)
        self.tabs.addTab(presence,'Tag Presence')

        history=QWidget(); hl=QVBoxLayout(history)
        filters=QHBoxLayout(); hl.addLayout(filters)
        self.search=QLineEdit(); self.search.setPlaceholderText('EPC / TID, reader, antenna, zone, session'); filters.addWidget(self.search)
        self.date_from=QLineEdit(); self.date_from.setPlaceholderText('From YYYY-MM-DD'); filters.addWidget(self.date_from)
        self.date_to=QLineEdit(); self.date_to.setPlaceholderText('To YYYY-MM-DD'); filters.addWidget(self.date_to)
        refresh=QPushButton('Refresh'); refresh.clicked.connect(self.refresh_history); filters.addWidget(refresh)
        export=QPushButton('Export CSV'); export.clicked.connect(self.export_csv); filters.addWidget(export)
        self.history=self._table(['Time','TID / EPC','Reader','Antenna','Zone','Status','Session']); hl.addWidget(self.history)
        self.tabs.addTab(history,'Read History')

        diagnostic=QWidget(); dl=QVBoxLayout(diagnostic)
        self.diagnostics=QLabel('SDK bridge: ' + ('available' if BRIDGE.exists() else 'unavailable')); self.diagnostics.setWordWrap(True); dl.addWidget(self.diagnostics)
        copy=QPushButton('Copy Diagnostics'); copy.clicked.connect(lambda: QApplication.clipboard().setText(self.diagnostics.text())); dl.addWidget(copy)
        dl.addStretch(); self.tabs.addTab(diagnostic,'Diagnostics')
        self.refresh_readers(); self.refresh_history()
        self.presence_timer=QTimer(self); self.presence_timer.timeout.connect(self.refresh_presence)
        self.presence_timer.start(1000)

    @staticmethod
    def _table(headers):
        table=QTableWidget(0,len(headers)); table.setHorizontalHeaderLabels(headers)
        table.setAlternatingRowColors(True); table.horizontalHeader().setStretchLastSection(True)
        return table

    def refresh_readers(self):
        current=self.reader.currentText(); self.reader.blockSignals(True); self.reader.clear()
        self.reader.addItems([r['id'] for r in self.store.configs('rfid_readers')]); self.reader.setCurrentText(current)
        self.reader.blockSignals(False); self.load_reader(self.reader.currentText())

    def load_reader(self, reader_id):
        self._update_ownership()
        cfg=next((r for r in self.store.configs('rfid_readers') if r['id']==reader_id),None)
        if not cfg: return
        self.name.setText(cfg.get('name','')); self.model.setText(cfg.get('model','CF811'))
        self.kind.setCurrentText(cfg.get('type','cf81x')); self.ip.setText(cfg.get('ip',''))
        self.port.setValue(int(cfg.get('port') or 2022)); self.reconnect.setValue(float(cfg.get('reconnect_seconds',3)))
        self.timeout.setValue(float(cfg.get('timeout',3))); self.enabled.setChecked(cfg.get('enabled',True))
        for row, antenna in enumerate(cfg.get('antennas',[])):
            if 1 <= int(antenna.get('port',0)) <= 8:
                i=int(antenna['port'])-1
                for col,value in [(1,str(int(antenna.get('enabled',True)))),(2,antenna.get('name','')),
                                  (3,antenna.get('zone_id','')),(4,str(antenna.get('rssi_threshold',-120))),
                                  (5,str(antenna.get('presence_timeout',15))),(6,str(antenna.get('power',26)))]:
                    self.ant_table.item(i,col).setText(value)

    def set_owned_readers(self, readers):
        self.owned_readers=set(readers)
        self._update_ownership()

    def _update_ownership(self):
        owned=self.reader.currentText() in self.owned_readers
        self.owner_label.setText('Controlled by Monitoring Session' if owned else '')
        for button in self.manual_buttons: button.setEnabled(not owned)

    def save(self):
        reader_id=self.reader.currentText()
        if not reader_id: return
        if reader_id in self.owned_readers:
            QMessageBox.information(self, 'RFID configuration', 'Controlled by Monitoring Session. Stop Monitoring before editing this reader.')
            return
        cfg=next(r for r in self.store.configs('rfid_readers') if r['id']==reader_id)
        cfg.update(name=self.name.text().strip() or reader_id,model=self.model.text().strip(),type=self.kind.currentText(),
                   ip=self.ip.text().strip(),port=self.port.value(),reconnect_seconds=self.reconnect.value(),
                   timeout=self.timeout.value(),enabled=self.enabled.isChecked())
        try:
            cfg['antennas']=[dict(port=i+1,enabled=self.ant_table.item(i,1).text() in ('1','true','True'),
                                  name=self.ant_table.item(i,2).text(),zone_id=self.ant_table.item(i,3).text(),
                                  rssi_threshold=float(self.ant_table.item(i,4).text()),
                                  presence_timeout=float(self.ant_table.item(i,5).text()),
                                  power=int(self.ant_table.item(i,6).text())) for i in range(8)]
            if any(not 0 <= a['power'] <= 33 for a in cfg['antennas']):
                raise ValueError('Antenna power must be between 0 and 33 dBm.')
            self.store.save('rfid_readers',cfg)
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self,'RFID configuration',str(exc)); return
        self.saved.emit()

    def on_status(self, reader, status):
        if status.startswith('Inventory'):
            self.inventory = 'Running' if status.endswith('running') else 'Stopped'
        else:
            self.connection = status
        self._summary(reader)
        self.diagnostics.setText(f'SDK bridge: {"available" if BRIDGE.exists() else "unavailable"}  |  Reader: {reader} {self.connection}  |  Inventory: {self.inventory}  |  Bridge: {status}  |  Last read: {self.last_read}  |  Reads: {self.total}  |  Reconnection attempts: {self.retries}  |  Last error: {self.last_error}')
        if status in ('Disconnected','Connecting') or status.startswith(('Error:', 'Disconnected:')):
            for key,values in self.live_rows.items(): values[-1]='Uncertain'
            self._render()

    def on_read(self, read):
        key=(read.reader_id,read.tid or read.uid)
        cfg=next((r for r in self.store.configs('rfid_readers') if r['id']==read.reader_id),{})
        antenna=next((a for a in cfg.get('antennas',[]) if str(a['port'])==read.antenna),{})
        zone=antenna.get('zone_id') or cfg.get('zone_id','')
        now=read.time.isoformat(timespec='seconds'); self.total+=1
        self.last_read=now
        if key not in self.live_rows:
            self.live_rows[key]=['' if read.tid else read.uid,read.tid,read.reader_id,read.antenna,zone,
                                 str(read.strength or ''),now,now,'1','Present']
        else:
            row=self.live_rows[key]; row[3]=read.antenna; row[4]=zone; row[5]=str(read.strength or '')
            row[7]=now; row[8]=str(int(row[8])+1); row[9]='Present'
        self._summary(read.reader_id)
        if monotonic()-self.last_paint >= .25:
            self._render(); self.last_paint=monotonic()

    def _summary(self, reader):
        ports={r[3] for r in self.live_rows.values() if r[-1]=='Present'}
        self.summary.setText(f'{reader}: {self.connection}  |  Inventory {self.inventory}  |  '
                             f'{len(self.live_rows)} unique tags  |  {self.total} reads  |  '
                             f'{len(ports)} active antennas  |  Last read {self.last_read}')
        self.summary.setStyleSheet('color: #4ade80' if self.connection=='Connected' else 'color: #fca5a5')

    def _render(self):
        self.table.setRowCount(len(self.live_rows)); self.presence.setRowCount(len(self.live_rows))
        for i,row in enumerate(self.live_rows.values()):
            for j,value in enumerate(row): self.table.setItem(i,j,QTableWidgetItem(str(value)))
            for j,value in enumerate([row[1] or row[0],row[2],row[3],row[4],row[7],row[9]]):
                self.presence.setItem(i,j,QTableWidgetItem(str(value)))

    def clear_display(self):
        self.live_rows.clear(); self.total=0; self._render(); self._summary(self.reader.currentText())

    def refresh_presence(self):
        if not self.live_rows: return
        with self.store.db.connect() as conn:
            rows=conn.execute('SELECT reader_id,uid,status FROM rfid_presence').fetchall()
        statuses={(r['reader_id'],r['uid']):r['status'] for r in rows}
        changed=False
        for key,row in self.live_rows.items():
            status=statuses.get(key)
            if status and status != row[-1]: row[-1]=status; changed=True
        if changed or monotonic()-self.last_paint >= 1:
            self._render(); self.last_paint=monotonic()

    def refresh_history(self):
        with self.store.db.connect() as conn:
            rows=conn.execute('SELECT time,uid,reader_id,status,payload FROM rfid_reads ORDER BY time DESC LIMIT 1000').fetchall()
        selected=[]
        for row in rows:
            payload=json.loads(row['payload']); zone=payload.get('zone',''); antenna=payload.get('antenna','')
            values=[row['time'],row['uid'],row['reader_id'],antenna,zone,row['status'],payload.get('session_id','')]
            if self.date_from.text() and values[0][:10]<self.date_from.text(): continue
            if self.date_to.text() and values[0][:10]>self.date_to.text(): continue
            if self.search.text().lower() not in ' '.join(map(str,values)).lower(): continue
            selected.append(values)
        self.history.setRowCount(len(selected))
        for i,row in enumerate(selected):
            for j,value in enumerate(row): self.history.setItem(i,j,QTableWidgetItem(str(value)))

    def export_csv(self):
        path,_=QFileDialog.getSaveFileName(self,'Export RFID history','','CSV files (*.csv)')
        if not path: return
        with open(path,'w',newline='',encoding='utf-8-sig') as stream:
            writer=csv.writer(stream); writer.writerow([self.history.horizontalHeaderItem(i).text() for i in range(self.history.columnCount())])
            for row in range(self.history.rowCount()):
                writer.writerow([self.history.item(row,col).text() for col in range(self.history.columnCount())])
