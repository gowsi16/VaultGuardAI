"""Device ownership tests use a clearly labelled simulated reader worker."""
from datetime import datetime, timezone
from queue import Empty, Queue
from types import SimpleNamespace

import pytest
from config import default_config
from core.monitoring_modes import UNIFIED, CAMERA, RFID
from core.runtime import Runtime
from database.database_manager import Database
from services.phase2 import activate_phase2
from services.rfid import Read
from ui.main_window import MainWindow


class SimulatedReaderWorker:
    instances = []

    def __init__(self, config):
        self.config=config
        self.status='Disconnected'
        self.auto_inventory=False
        self.adapter=SimpleNamespace(inventory=False,antenna_mask=1)
        self.events=Queue()
        self.closed=False
        self.starts=0
        self.__class__.instances.append(self)

    def start(self):
        self.status='Connected'
        self.events.put(('status','Connected'))
        if self.auto_inventory:
            self.control('start')

    def control(self, action):
        if action == 'start' and not self.adapter.inventory:
            self.adapter.inventory=True; self.starts+=1
            self.events.put(('inventory',True))
        elif action == 'stop':
            self.adapter.inventory=False
            self.events.put(('inventory',False))

    def poll(self):
        try: return self.events.get_nowait()
        except Empty: return None

    def close(self):
        self.closed=True
        self.adapter.inventory=False


@pytest.fixture
def mode_app(qt, tmp_path, monkeypatch):
    SimulatedReaderWorker.instances.clear()
    monkeypatch.setattr('services.enterprise_runtime.ReaderWorker',SimulatedReaderWorker)
    cfg=default_config()
    for camera in cfg['cameras'].values(): camera['type']='disabled'
    for model in cfg['models'].values(): model['enabled']=False
    db=Database(tmp_path/'data'); activate_phase2(cfg,db)
    reader=next(r for r in db_reader_configs(db) if r['id']=='entrance-reader')
    reader.update(type='cf81x',enabled=True,ip='127.0.0.1',port=2022)
    from database.enterprise import EnterpriseStore
    EnterpriseStore(db).save('rfid_readers',reader)
    window=MainWindow(tmp_path,cfg,db)
    runtime=Runtime(tmp_path,cfg,db,window)
    yield runtime,window,db,reader['id']
    runtime.stop()
    window.close()


def db_reader_configs(db):
    from database.enterprise import EnterpriseStore
    return EnterpriseStore(db).configs('rfid_readers')


@pytest.mark.parametrize('mode,reader_expected,camera_expected',[
    (UNIFIED,True,True),(CAMERA,False,True),(RFID,True,False)])
def test_mode_starts_only_owned_workers(mode_app, monkeypatch, mode, reader_expected, camera_expected):
    runtime,window,db,reader_id=mode_app
    camera_starts=[]; inference_starts=[]
    monkeypatch.setattr(runtime.cameras,'start',lambda: camera_starts.append(True))
    monkeypatch.setattr(runtime.inference,'start',lambda: inference_starts.append(True))
    window.mode_selector.setCurrentText(mode)
    runtime.start(); runtime.start()
    assert window.mode_selector.isEnabled() is False
    assert bool(camera_starts) == camera_expected
    assert bool(inference_starts) == camera_expected
    assert (reader_id in runtime.enterprise.adapters) == reader_expected
    if reader_expected:
        assert runtime.enterprise.reader_owners[reader_id] == 'session'
        assert SimulatedReaderWorker.instances[0].starts == 1
        runtime.enterprise.rfid_command(reader_id,'stop')
        assert SimulatedReaderWorker.instances[0].adapter.inventory
    if mode == RFID:
        assert window.live_stack.currentWidget() is window.rfid_session_view
        assert runtime.enterprise.adapters[reader_id].adapter.inventory
        runtime.enterprise.adapters[reader_id].events.put(('read',Read(reader_id,'000012',datetime.now(timezone.utc),'1',-40,tid='000012')))
        runtime.enterprise.poll()
        assert window.rfid_session_view.total_reads == 1
    runtime.stop_monitoring()
    assert window.mode_selector.isEnabled()
    rows=db.monitoring_history()
    assert len(rows)==1 and rows[0]['mode']==mode and rows[0]['end']
    if mode == RFID:
        assert rows[0]['entries']==rows[0]['exits']==0
        assert len(db.get_monitoring_session(rows[0]['id'])['reads'])==1


def test_switch_modes_after_stop_and_adopt_standalone_reader(mode_app, monkeypatch):
    runtime,window,db,reader_id=mode_app
    monkeypatch.setattr(runtime.cameras,'start',lambda: None)
    monkeypatch.setattr(runtime.inference,'start',lambda: None)
    runtime.enterprise.rfid_command(reader_id,'connect')
    manual=runtime.enterprise.adapters[reader_id]
    manual.control('start')
    window.mode_selector.setCurrentText(CAMERA)
    runtime.start()
    assert runtime.enterprise.reader_owners[reader_id]=='manual'
    manual.events.put(('read',Read(reader_id,'000099',datetime.now(timezone.utc),'1',-40,tid='000099')))
    runtime.enterprise.poll()
    runtime.stop_monitoring()
    assert not manual.closed
    camera_session=db.monitoring_history()[0]['id']
    assert not db.get_monitoring_session(camera_session)['reads']
    window.mode_selector.setCurrentText(UNIFIED)
    runtime.start()
    assert runtime.enterprise.adapters[reader_id] is manual
    assert manual.starts==1
    runtime.stop_monitoring()
    assert manual.closed
    assert [row['mode'] for row in db.monitoring_history()] == [UNIFIED,CAMERA]


def test_shutdown_closes_active_rfid_session(mode_app):
    runtime,window,db,reader_id=mode_app
    window.mode_selector.setCurrentText(RFID)
    runtime.start()
    runtime.stop()
    assert SimulatedReaderWorker.instances[0].closed
    assert db.monitoring_history()[0]['end'] is not None


def test_unified_continues_when_reader_reports_failure(mode_app, monkeypatch):
    runtime,window,db,reader_id=mode_app
    camera_starts=[]
    monkeypatch.setattr(runtime.cameras,'start',lambda: camera_starts.append(True))
    monkeypatch.setattr(runtime.inference,'start',lambda: None)
    runtime.start()
    reader=runtime.enterprise.adapters[reader_id]
    reader.status='Disconnected'
    reader.events.put(('status','Disconnected'))
    reader.events.put(('error','Simulated reader connection failure'))
    runtime.enterprise.poll()
    runtime.sessions.worker.submit(lambda: None).result()
    assert camera_starts and runtime.started
    assert runtime.enterprise.reader_status[reader_id]=='Disconnected'
    assert 'Simulated reader connection failure' in window.rfid_monitor.diagnostics.text()
    assert not runtime.sessions.person_monitor._rule_active(dict(
        trigger='tick',zone_id='entrance',conditions=[dict(field='rfid_valid')]))
    runtime.stop_monitoring()


def test_stop_while_reader_is_connecting(mode_app, monkeypatch):
    runtime,window,db,reader_id=mode_app
    def connecting(self):
        self.status='Connecting'
        self.events.put(('status','Connecting'))
    monkeypatch.setattr(SimulatedReaderWorker,'start',connecting)
    window.mode_selector.setCurrentText(RFID)
    runtime.start()
    runtime.stop_monitoring()
    assert not runtime.started
    assert reader_id not in runtime.enterprise.adapters
    assert db.monitoring_history()[0]['end'] is not None


def test_camera_mode_marks_rfid_step_inactive(mode_app, monkeypatch):
    runtime,window,db,reader_id=mode_app
    monkeypatch.setattr(runtime.cameras,'start',lambda: None)
    monkeypatch.setattr(runtime.inference,'start',lambda: None)
    window.mode_selector.setCurrentText(CAMERA)
    runtime.start()
    monitor=runtime.sessions.person_monitor
    assert not monitor._rule_active(dict(trigger='tick',conditions=[dict(field='rfid_valid')]))
    assert monitor._rule_active(dict(trigger='tick',conditions=[dict(field='occupancy')]))
    from core.workflow_steps import project
    steps=project('person', [], rfid_available='inactive')
    assert next(step for step in steps if step['key']=='rfid')['status']=='Not Active'
    runtime.stop_monitoring()


def test_start_failure_rolls_back_session(mode_app, monkeypatch):
    runtime,window,db,reader_id=mode_app
    window.mode_selector.setCurrentText(RFID)
    monkeypatch.setattr(SimulatedReaderWorker,'start',lambda self: (_ for _ in ()).throw(RuntimeError('simulated startup failure')))
    with pytest.raises(RuntimeError,match='simulated startup failure'):
        runtime.start()
    assert not runtime.started
    assert window.mode_selector.isEnabled()
    assert db.monitoring_history()[0]['end'] is not None
