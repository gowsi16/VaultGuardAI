from datetime import datetime, timedelta, timezone
from copy import deepcopy
import json
import time
import numpy as np
import pytest

from config import default_config
from database.database_manager import Database
from core.person_monitor import PersonMonitor
from services.evidence_service import EvidenceService
from services.phase2 import activate_phase2, reconcile
from services.rfid import Read, ReaderWorker


@pytest.fixture
def env(tmp_path):
    cfg = default_config()
    db = Database(tmp_path/'data')
    activate_phase2(cfg,db)
    evidence = EvidenceService(db)
    m = PersonMonitor(cfg,db,evidence)
    yield m,datetime(2026,12,28,10,tzinfo=timezone.utc)
    m.flush_evidence(wait=True)
    evidence.close()


def person(m,at,track=1,camera='entrance'):
    p=m._journey(camera,track,at)
    m.tracks[camera,str(track)]=p
    return p


def test_authority_and_combined_counters(env):
    m,at=env
    room=person(m,at,camera='vault')
    assert m.cross(room,'ENTRY',at) is None
    p=person(m,at)
    visit=m.cross(p,'ENTRY',at)
    assert visit.startswith('VIS-')
    assert m.occupancy('vault')==1
    assert m.cross(p,'ENTRY',at) is None
    s=m.snapshot(at)['session']
    assert (s['entries'],s['exits'])==(1,0)
    assert m.snapshot(at)['instruction'].startswith('ONE PERSON INSIDE')
    assert any(r['rule_id'].endswith('R16') for r in m.store.rows('violations'))
    m.cross(p,'EXIT',at+timedelta(seconds=5))
    assert m.occupancy('vault')==0
    closed=m.snapshot(at+timedelta(seconds=5))
    assert closed['duration']==5
    assert closed['session']['status']=='COMPLETED'
    m.cross(p,'ENTRY',at+timedelta(seconds=6))
    new=m.snapshot(at+timedelta(seconds=6))['session']
    assert new['id']!=s['id'] and (new['entries'],new['exits'])==(1,0)


def test_branch_unknown_correction_and_persistence(env):
    m,at=env
    assert m.snapshot(at)['branch_occupancy'] is None
    assert m.snapshot(at)['live_outside'] == 0
    reconcile(m,'branch',5,'Opening count','operator',at)
    p=person(m,at)
    m.cross(p,'ENTRY',at)
    assert m.snapshot(at)['branch_occupancy']==5
    assert m.snapshot(at)['live_inside']==0
    assert m.occupancy('vault')==1
    reconcile(m,'vault',2,'Recorded supporting observation','operator',at)
    assert m.occupancy('vault')==2
    with m.db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM occupancy_events').fetchone()[0]==1
        assert conn.execute('SELECT COUNT(*) FROM phase2_manual_corrections').fetchone()[0]==2
    assert m.snapshot(at)['live_inside']==0
    assert m.snapshot(at)['branch_occupancy']==5


def test_unresolved_exit_keeps_visit_open(env):
    m,at=env
    p=person(m,at)
    m.cross(p,'ENTRY',at)
    other=person(m,at,2)
    m.cross(other,'EXIT',at+timedelta(seconds=2))
    assert m.occupancy('vault')==0
    assert m.store.rows('visits')[0]['exit'] is None
    assert m.snapshot(at)['session']['status']=='COMPLETED'


def test_tag_registration_presence_and_reader_loss(env):
    m,at=env
    m.store.register_tag('T1','Visitor tag')
    reader=next(r for r in m.store.configs('rfid_readers') if r['id']=='entrance-reader')
    reader.update(enabled=True,type='keyboard',presence_timeout=5)
    m.store.save('rfid_readers',reader);m.reload()
    p=person(m,at);p['scanning']=True
    m.reader_health(reader['id'],True,at)
    assert m.rfid(Read(reader['id'],'T1',at))=='Registered and authorized'
    m.rfid(Read(reader['id'],'T1',at+timedelta(seconds=1)))
    assert m.occupancy('vault')==0 and p['employee'] is None
    with m.db.connect() as conn:
        assert conn.execute('SELECT read_count FROM rfid_presence').fetchone()[0]==2
    m.reader_health(reader['id'],False,at)
    m.tick(at+timedelta(seconds=10))
    assert not any(e['event']=='rfid_presence_lost' for e in m.store.rows('tracking_events'))
    m.reader_health(reader['id'],True,at+timedelta(seconds=11))
    m.tick(at+timedelta(seconds=12))
    assert any(e['event']=='rfid_presence_lost' for e in m.store.rows('tracking_events'))


def test_rule_preview_and_rollback(env):
    m,at=env
    rule=next(r for r in m.store.configs('rules') if r['id']=='phase2-entrance-R16')
    before=m.store.rows('rule_evaluations')
    assert m.rules.test(rule,{'occupancy':1},at)
    assert not m.rules.test(rule,{'occupancy':0},at)
    assert m.store.rows('rule_evaluations')==before
    rule['enabled']=False;m.store.save('rules',rule)
    restored=m.store.rollback_rule(rule['id'],1)
    assert restored['version']==3 and restored['enabled']


def test_missing_card_capability_is_not_absence(env):
    m,at=env
    p=person(m,at);p['scanning']=True;p['card_visible']=None
    m.evaluate('tick',p,at)
    rules={r['rule_id'] for r in m.store.rows('violations')}
    assert 'phase2-entrance-R34' in rules
    assert 'phase2-entrance-R03' not in rules


def test_reader_io_runs_outside_caller():
    import threading
    calls=[]
    class Adapter:
        def connect(self): calls.append(threading.get_ident())
        def poll(self): calls.append(threading.get_ident());return None
        def close(self): calls.append(threading.get_ident())
    worker=ReaderWorker(dict(id='test',type='sdk'),lambda cfg:Adapter())
    worker.start();time.sleep(.08);worker.close()
    assert calls and threading.get_ident() not in calls


def test_three_quality_samples_distinct():
    from engines.quality_engine import SampleCollector
    cfg=default_config();cfg['system'].update(capture_frames=2,stable_seconds=0,blur_threshold=0)
    cfg['models']['face'].update(enabled=True,min_size=4)
    collector=SampleCollector(cfg,'face')
    at=datetime.now(timezone.utc)
    results=[]
    for i in range(12):
        frame=np.random.default_rng(i//2).integers(40,200,(80,80,3),dtype=np.uint8)
        sample=collector.observe(at+timedelta(seconds=i*.2),frame,(10,10,50,60,.99))
        if sample:results.append(sample)
    assert len(results)==3 and len({s['digest'] for s in results})==3
    assert len({s['time'] for s in results})==3


def test_phase2_runtime_uses_one_ledger(tmp_path):
    from core.session_service import SessionService
    cfg=default_config();db=Database(tmp_path/'data');activate_phase2(cfg,db)
    service=SessionService(cfg,db)
    try:
        service.initialize()
        assert service.manager is None
        state=service.cycle({})
        assert state['phase2'] and state['live_outside'] == 0
    finally:service.stop()


def test_static_scene_is_not_frozen():
    from cameras.camera_worker import StreamProgress
    watch=StreamProgress(5)
    assert not watch.frozen(None,0)
    assert not watch.frozen(None,20)
    for i in range(10):assert not watch.frozen(i+1,i)
    assert watch.frozen(10,16)


def test_combined_pdf_contains_real_records(env,tmp_path):
    from services.phase2_reports import export
    m,at=env
    p=person(m,at);m.cross(p,'ENTRY',at);m.cross(p,'EXIT',at+timedelta(seconds=2))
    sid=m.snapshot(at)['session']['id']
    path=tmp_path/'session.pdf'
    export(m.db,'combined',sid,path)
    assert path.read_bytes().startswith(b'%PDF') and path.stat().st_size>1000
    assert m.store.rows('combined_sessions')[0]['report']==str(path)


def test_recording_background_and_prebuffer_bound(env):
    from services.recording import RecordingWorker
    from services.operational_settings import DEFAULTS
    m,at=env
    settings=deepcopy(DEFAULTS['recording']);settings.update(width=320,buffer_mib=4,post_seconds=0)
    worker=RecordingWorker(m.db,settings)
    frame=np.zeros((64,96,3),np.uint8)
    for i in range(6):
        worker.submit('entrance',at+timedelta(seconds=i),frame,i in (2,3),'test-session')
    worker.close()
    assert worker.bytes<=4*1048576
    with m.db.connect() as conn:rows=conn.execute('SELECT * FROM recordings').fetchall()
    assert rows and all(r['status']=='COMPLETE' for r in rows)
    assert all((m.db.directory/r['path']).is_file() for r in rows)


def test_three_camera_phase2_navigation(env,qt):
    from ui.main_window import MainWindow,NAV
    m,at=env
    window=MainWindow(m.db.directory,m.cfg,m.db)
    try:
        assert len(window.live.metrics)==4
        assert window.stack.count()==len(NAV)==4
        assert window.configuration.count()==7
        assert window.stack.widget(1) is window.evidence_browser
        assert window.stack.widget(3) is window.configuration
        assert window.enterprise.employees not in [window.stack.widget(i) for i in range(4)]
        window.live.update_state(m.snapshot(at))
        assert window.live.metrics[0].value.text()=='0'
    finally:window.close()


@pytest.mark.parametrize('count,maximum',[(1,False),(2,False),(5,True)])
def test_default_occupancy_sop(env,count,maximum):
    m,at=env
    for i in range(count):m.cross(person(m,at,i),'ENTRY',at)
    violations=m.store.rows('violations')
    assert any(v['rule_id'].endswith('R16') for v in violations)
    assert any(v['rule_id'].endswith('R17') for v in violations)==maximum


def test_individual_dwell_exceeds_ten_minutes(env):
    m,at=env
    p=person(m,at);m.cross(p,'ENTRY',at)
    m.tick(at+timedelta(seconds=601))
    assert any(v['rule_id'].endswith('R18') for v in m.store.rows('violations'))


def test_restart_keeps_physical_count_and_unknown_gap(env):
    m,at=env
    m.cross(person(m,at),'ENTRY',at)
    recovered=PersonMonitor(m.cfg,m.db,m.evidence)
    assert recovered.occupancy('vault')==1
    assert recovered.store.rows('visits')[0]['exit'] is None
    assert any(e['event']=='monitoring_gap' for e in recovered.store.rows('tracking_events'))


def test_stop_occupied_preserves_visit(tmp_path):
    from core.session_service import SessionService
    cfg=default_config();db=Database(tmp_path/'data');activate_phase2(cfg,db)
    service=SessionService(cfg,db);service.initialize()
    m=service.person_monitor;at=datetime.now(timezone.utc)
    m.cross(person(m,at),'ENTRY',at)
    service.stop()
    assert m.occupancy('vault')==1
    assert m.store.rows('combined_sessions')[0]['status']=='INTERRUPTED'
    assert m.store.rows('visits')[0]['exit'] is None
