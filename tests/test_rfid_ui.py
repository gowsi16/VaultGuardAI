from datetime import datetime, timezone
from PySide6.QtCore import QThread

from config import default_config
from database.database_manager import Database
from database.enterprise import EnterpriseStore
from services.rfid import Read
from ui.rfid_monitor import RFIDMonitor


def test_monitor_updates_on_gui_thread_and_clear_keeps_history(qt, tmp_path):
    db=Database(tmp_path/'data'); store=EnterpriseStore(db); store.seed(default_config())
    widget=RFIDMonitor(store)
    assert widget.thread() == QThread.currentThread()
    read=Read('entrance-reader','000012',datetime.now(timezone.utc),'1',-52,tid='000012')
    widget.on_read(read); widget.on_read(read)
    assert widget.table.rowCount()==1
    assert widget.live_rows[('entrance-reader','000012')][8]=='2'
    with db.connect() as conn:
        before=conn.execute('SELECT COUNT(*) FROM rfid_reads').fetchone()[0]
    widget.clear_display()
    assert widget.table.rowCount()==0
    with db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM rfid_reads').fetchone()[0]==before
    widget.close()
