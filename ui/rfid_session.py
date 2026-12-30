"""Read-only RFID view shown in Live Monitoring's RFID mode."""
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QTableWidget, QTableWidgetItem


class RFIDSessionView(QWidget):
    def __init__(self):
        super().__init__()
        self.rows = {}
        self.statuses = {}
        self.reader_names = {}
        self.antenna_config = {}
        self.total_reads = 0
        self.last_read = 'Never'
        layout = QVBoxLayout(self)
        cards = QHBoxLayout(); layout.addLayout(cards)
        self.values = {}
        for title in ('Connected readers', 'Active antennas', 'Currently observed tags', 'Total reads', 'Last read time'):
            card = QFrame(objectName='card'); body = QVBoxLayout(card)
            body.addWidget(QLabel(title)); value = QLabel('0'); value.setStyleSheet('font-size:22px;font-weight:700;color:#dbe7f5;')
            body.addWidget(value); self.values[title] = value; cards.addWidget(card, 1)
        self.values['Last read time'].setText('Never')
        self.status_label = QLabel('Readers disconnected'); layout.addWidget(self.status_label)
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(['Reader', 'EPC', 'TID', 'Antenna', 'Zone', 'RSSI',
                                               'First seen', 'Last seen', 'Read count / presence'])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)

    def reset(self):
        self.rows.clear(); self.statuses.clear(); self.total_reads=0; self.last_read='Never'
        self.table.setRowCount(0); self.refresh()

    def configure(self, readers):
        self.reader_names={r['id']:r.get('name') or r['id'] for r in readers}
        self.antenna_config={r['id']: sum(bool(a.get('enabled', True)) for a in r.get('antennas', []))
                             if r.get('antennas') else 1 for r in readers}
        self.refresh()

    def on_status(self, reader, status):
        self.statuses[reader]=status
        if status != 'Connected' and not status.startswith('Inventory'):
            for key,row in self.rows.items():
                if key[0] == reader: row[-1]='Uncertain'
        self.refresh()

    def on_read(self, read, zone=''):
        key=(read.reader_id, read.tid or read.uid)
        now=read.time.isoformat(timespec='seconds')
        if key not in self.rows:
            self.rows[key]=[read.reader_id, '' if read.tid else read.uid, read.tid,
                            read.antenna, zone, str(read.strength) if read.strength is not None else '',
                            now, now, 0, 'Present']
        row=self.rows[key]; row[3]=read.antenna; row[4]=zone; row[5]=str(read.strength) if read.strength is not None else ''
        row[7]=now; row[8]+=1; row[9]='Present'
        self.total_reads+=1; self.last_read=now
        self.refresh()

    def refresh(self):
        connected=sum(status=='Connected' for status in self.statuses.values())
        antennas=sum(self.antenna_config.get(reader, 0) for reader,status in self.statuses.items() if status == 'Connected')
        present={key[1] for key,row in self.rows.items() if row[9]=='Present'}
        for title,value in [('Connected readers',connected),('Active antennas',antennas),
                            ('Currently observed tags',len(present)),('Total reads',self.total_reads),
                            ('Last read time',self.last_read)]:
            self.values[title].setText(str(value))
        self.status_label.setText('  |  '.join(f'{self.reader_names.get(reader, reader)}: {status}' for reader,status in self.statuses.items()) or 'Readers disconnected')
        self.table.setRowCount(len(self.rows))
        for index,row in enumerate(self.rows.values()):
            for column,value in enumerate(row[:8]+[f'{row[8]} / {row[9]}']):
                self.table.setItem(index,column,QTableWidgetItem(str(value)))

    def sync_presence(self, db):
        with db.connect() as conn:
            statuses={(r['reader_id'],r['uid']):r['status'] for r in conn.execute(
                'SELECT reader_id,uid,status FROM rfid_presence')}
        changed=False
        for key,row in self.rows.items():
            status=statuses.get(key)
            if status and status != row[9]: row[9]=status; changed=True
        if changed: self.refresh()
