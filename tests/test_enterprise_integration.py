from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3

import cv2
import numpy as np
import pytest

from config import default_config
from core.person_monitor import PersonMonitor
from database.database_manager import Database
from database.schema import MIGRATIONS
from engines.directional_lines import DirectionalLines
from inference.inference_worker import Observation
from services.evidence_service import EvidenceService
from services.enterprise_exports import export
from services.rfid import create_reader


def test_additive_migration_backup(tmp_path):
    path = tmp_path / 'vault.sqlite3'
    with sqlite3.connect(path) as conn:
        conn.executescript(MIGRATIONS[0] + '\nPRAGMA user_version=1;')
        conn.execute("INSERT INTO application_settings VALUES ('legacy','retained')")
    db = Database(tmp_path)
    with db.connect() as conn:
        assert conn.execute("SELECT value FROM application_settings WHERE name='legacy'").fetchone()[0] == 'retained'
        assert conn.execute('PRAGMA user_version').fetchone()[0] == len(MIGRATIONS)
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
    backup = next(tmp_path.glob('vault.pre-v2.*.sqlite3'))
    with sqlite3.connect(backup) as conn:
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 1


def test_directed_line_segment_and_rearm():
    engine = DirectionalLines([dict(id='entry', kind='entry_line', points=[[.2,.5],[.8,.5]])])
    at = datetime.now(timezone.utc)
    events = []
    for i,y in enumerate([30,45,60,65,70,70,30,30,60,65]):
        events += engine.observe(at+timedelta(seconds=i/10), {1:(30,0,50,y)}, (100,100,3))
    assert events == [(1,'ENTRY'), (1,'ENTRY')]
    engine.reset()
    events = []
    for i,y in enumerate([30,60,65]):
        events += engine.observe(at+timedelta(seconds=i/10), {1:(85,0,95,y)}, (100,100,3))
    assert events == []


def test_observation_evidence_and_exports(tmp_path):
    db = Database(tmp_path)
    evidence = EvidenceService(db)
    monitor = PersonMonitor(default_config(), db, evidence)
    frame = np.full((100,100,3), 150, np.uint8)
    at = datetime.now(timezone.utc)
    try:
        for i,y in enumerate([30,60,70,75,30,20]):
            monitor.observe({'vault': Observation(at+timedelta(seconds=i/5), frame,
                tracks={1:(25,0,75,y)}, cards=[(30,20,40,25)], faces=[(40,2,50,15)], card_available=True, face_available=True)})
        records = monitor.store.rows('visits')
        assert len(records) == 1 and records[0]['exit']
        assert monitor.occupancy('vault') == 0
        kinds = {r['kind'] for r in monitor.store.rows('evidence_records')}
        assert {'arrival','card','face','entry','exit','person_with_card'} <= kinds
        for kind in ('pdf','csv'):
            target = tmp_path / ('audit.' + kind)
            export(db, kind, records[0]['id'], target)
            assert target.stat().st_size > 100
        assert (tmp_path/'audit.pdf').read_bytes().startswith(b'%PDF')
        rule = next(r for r in monitor.store.configs('rules') if r['id']=='vault-R03')
        rule['actions'] = ['video']
        p = next(iter(monitor.tracks.values()))
        monitor.violation(rule, p, {}, at+timedelta(seconds=1), records[0]['id'])
        video = next(r for r in monitor.store.rows('evidence_records') if r['kind']=='video')
        cap = cv2.VideoCapture(str(tmp_path/video['path']))
        try: assert cap.read()[0]
        finally: cap.release()
    finally:
        evidence.close()


def test_reader_disconnect_and_simulator_contract(tmp_path):
    db = Database(tmp_path); evidence = EvidenceService(db)
    monitor = PersonMonitor(default_config(), db, evidence)
    config = dict(id='r', zone_id='entrance', type='simulator', enabled=True)
    monitor.store.save('rfid_readers', config); monitor.reload()
    at = datetime.now(timezone.utc)
    try:
        monitor.reader_health('r', False, at)
        monitor.reader_health('r', False, at)
        alerts = [v for v in monitor.store.rows('violations') if v['rule_id']=='entrance-R08']
        assert len(alerts) == 1
        monitor.reader_health('r', True, at)
        reader = create_reader(config); reader.connect(); reader.inject('TAG')
        event = reader.poll()
        assert event.simulated and event.uid=='TAG' and reader.poll() is None
        reader.close()
        with pytest.raises(ValueError): reader.inject('TAG')
        with pytest.raises(RuntimeError): create_reader(dict(config,type='serial')).connect()
    finally: evidence.close()


def test_manual_cross_camera_merge_and_local_ids(tmp_path):
    db = Database(tmp_path); evidence = EvidenceService(db)
    monitor = PersonMonitor(default_config(), db, evidence)
    at = datetime.now(timezone.utc)
    try:
        first = monitor._journey('entrance', 1, at)
        second = monitor._journey('vault', 1, at+timedelta(seconds=5))
        assert first['id'] != second['id']
        monitor.merge_journeys(first['id'], second['id'], 'Operator reviewed both camera records', 'test operator')
        with db.connect() as conn:
            assert conn.execute("SELECT location FROM journeys WHERE id=?", (second['id'],)).fetchone()[0] == 'MERGED'
            assert conn.execute("SELECT COUNT(*) FROM tracking_events WHERE journey_id=?", (first['id'],)).fetchone()[0] == 3
            assert conn.execute("SELECT COUNT(*) FROM audit_logs WHERE action='JOURNEYS_MERGED'").fetchone()[0] == 1
    finally: evidence.close()


@pytest.mark.skipif(os.name != 'nt', reason='Windows DPAPI functional correctness')
def test_os_secret_roundtrip():
    from services.credentials import _dpapi
    plaintext = b'rtsp://test-user:test-password@127.0.0.1/stream'
    try:
        sealed = _dpapi(plaintext)
    except OSError as exc:
        if exc.errno in (2, 5, 1312):
            pytest.skip('OS account key material unavailable in this execution environment')
        raise
    assert plaintext not in sealed
    assert _dpapi(sealed, decrypt=True) == plaintext


def test_rule_schedule_unknown_evidence_and_cooldown(tmp_path):
    from core.rules import RuleEngine
    from database.enterprise import EnterpriseStore
    store = EnterpriseStore(Database(tmp_path)); store.seed(default_config())
    rule = next(r for r in store.configs('rules') if r['id']=='vault-R03')
    rule.update(schedule={'start':'22:00','end':'06:00','days':[0]}, grace=0, duration=0, cooldown=30)
    store.save('rules', rule); engine = RuleEngine(store)
    at = datetime(2026,12,28,23,tzinfo=timezone.utc)
    assert engine.evaluate('tick','vault','vault',None, {'occupancy':3}, at)
    assert not engine.evaluate('tick','vault','vault',None, {'occupancy':None}, at+timedelta(seconds=1))
    assert not engine.evaluate('tick','vault','vault',None, {'occupancy':3}, at+timedelta(seconds=2))
    assert engine.evaluate('tick','vault','vault',None, {'occupancy':3}, at+timedelta(seconds=31))
    assert not engine.evaluate('tick','vault','vault',None, {'occupancy':3}, at+timedelta(hours=12))


def test_new_configuration_pages_and_three_camera_grid(tmp_path, qt):
    from copy import deepcopy
    from ui.main_window import MainWindow, NAV
    from ui.enterprise import RecordDialog
    cfg = default_config()
    cfg['cameras']['branch'] = deepcopy(cfg['cameras']['entrance'])
    cfg['cameras']['branch'].update(type='disabled',name='Branch Entrance')
    cfg['roi']['branch'] = deepcopy(cfg['roi']['vault'])
    window = MainWindow(tmp_path, cfg, Database(tmp_path/'data'))
    try:
        assert len(window.live.cameras) == 3
        assert window.stack.count() == len(NAV)
        for index in range(len(NAV)):
            window.navigate(index); qt.processEvents()
            assert window.stack.currentIndex() == index
        rule = window.enterprise.store.configs('rules')[0]
        dialog = RecordDialog('rules', window.enterprise.store, cfg, rule)
        dialog.fields['name'].setText('Edited rule')
        dialog.save()
        assert not dialog.error.text()
        assert any(r['name']=='Edited rule' and r['version']==2 for r in window.enterprise.store.configs('rules'))
    finally: window.close()


def test_development_event_replay_isolated(tmp_path):
    from services.replay import replay
    payload = {'events':[
        {'time':'2026-12-28T10:00:00+00:00','event':'detected'},
        {'time':'2026-12-28T10:00:01+00:00','event':'entry'},
        {'time':'2026-12-28T10:00:05+00:00','event':'exit'}]}
    trace = tmp_path/'events.json'; trace.write_text(json.dumps(payload))
    path = replay(trace,tmp_path/'replay')
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT simulated FROM journeys').fetchone()[0] == 1
        assert db.execute('SELECT dwell FROM visits').fetchone()[0] == 4
        assert db.execute('SELECT compliance FROM visits').fetchone()[0] != 'COMPLIANT'
    with pytest.raises(ValueError): replay(trace,tmp_path/'replay')
