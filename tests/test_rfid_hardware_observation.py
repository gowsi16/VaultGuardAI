from datetime import datetime, timedelta, timezone

from config import default_config
from core.person_monitor import PersonMonitor
from database.database_manager import Database
from services.evidence_service import EvidenceService
from services.phase2 import activate_phase2
from services.rfid import Read


def test_tid_reads_overlap_timeout_and_disconnect(tmp_path):
    cfg=default_config(); db=Database(tmp_path/'data'); activate_phase2(cfg,db)
    evidence=EvidenceService(db)
    monitor=PersonMonitor(cfg,db,evidence)
    reader=next(r for r in monitor.store.configs('rfid_readers') if r['id']=='entrance-reader')
    reader.update(type='cf81x',enabled=True,antennas=[
        dict(port=1,enabled=True,zone_id='entrance',presence_timeout=5),
        dict(port=2,enabled=True,zone_id='vault',presence_timeout=5)])
    monitor.store.save('rfid_readers',reader); monitor.reload()
    now=datetime(2026,12,28,10,tzinfo=timezone.utc)
    monitor.reader_health(reader['id'],True,now)
    for tid,port in [('000012','1'),('000012','2'),('000034','2')]:
        assert monitor.rfid(Read(reader['id'],tid,now,port,-50,tid=tid))=='Observed'
    with db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM rfid_presence').fetchone()[0]==2
        assert conn.execute('SELECT read_count FROM rfid_presence WHERE uid=?',('000012',)).fetchone()[0]==2
        payload=conn.execute('SELECT payload FROM rfid_reads WHERE uid=? ORDER BY rowid DESC LIMIT 1',('000012',)).fetchone()[0]
        assert '"zone":"vault"' in payload and '"tid":"000012"' in payload
    assert monitor.occupancy('vault')==0
    monitor.reader_health(reader['id'],False,now)
    monitor.tick(now+timedelta(seconds=10))
    with db.connect() as conn:
        assert {r[0] for r in conn.execute('SELECT status FROM rfid_presence')}=={'Uncertain'}
    monitor.reader_health(reader['id'],True,now+timedelta(seconds=11))
    monitor.tick(now+timedelta(seconds=12))
    with db.connect() as conn:
        assert {r[0] for r in conn.execute('SELECT status FROM rfid_presence')}=={'Presence lost'}
    evidence.close()
