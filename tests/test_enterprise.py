from copy import deepcopy
from datetime import datetime, timedelta, timezone
import sqlite3

import numpy as np
import pytest

from config import default_config, validate_config, save_config, load_config
from core.person_monitor import PersonMonitor
from database.database_manager import Database
from database.enterprise import EnterpriseStore
from services.evidence_service import EvidenceService
from services.rfid import Read


@pytest.fixture
def env(tmp_path):
    cfg = default_config()
    db = Database(tmp_path / 'data')
    evidence = EvidenceService(db)
    monitor = PersonMonitor(cfg, db, evidence)
    store = monitor.store
    store.save('rfid_readers', dict(id='test', zone_id='vault', type='simulator', enabled=True, duplicate_seconds=2))
    for number in range(3):
        store.save('employees', dict(id=f'E{number}', name=f'Employee {number}', active=True, zones=['vault', 'entrance'],
                                    vault_access=True, rfid=f'T{number}', issued='2020-01-01', expires='2030-01-01'))
    monitor.reload()
    yield monitor, store, datetime(2026, 12, 28, 10, tzinfo=timezone.utc)
    evidence.close()


def person(m, at, track=1, camera='vault'):
    p = m._journey(camera, track, at)
    p['scanning'] = True
    m.tracks[(camera, str(track))] = p
    return p


def scan(m, at, tag='T0'):
    return m.rfid(Read('test', tag, at, simulated=True))


def test_valid_credential_never_counts_person(env):
    m, store, at = env
    p = person(m, at)
    assert scan(m, at) == 'Registered and authorized'
    assert p['verified'] and m.occupancy('vault') == 0
    sid = m.cross(p, 'ENTRY', at)
    assert sid and m.occupancy('vault') == 1
    assert store.rows('visits')[0]['verification'] == 'VERIFIED_CREDENTIAL'


def test_missing_rfid_and_idempotent_entry(env):
    m, store, at = env
    p = person(m, at)
    assert m.cross(p, 'ENTRY', at)
    assert m.cross(p, 'ENTRY', at) is None
    assert m.occupancy('vault') == 1
    assert any(r['severity'] == 'Critical' for r in store.rows('violations'))


def test_three_persons_two_credentials_remain_uncertain(env):
    m, store, at = env
    people = [person(m, at, i) for i in range(3)]
    assert scan(m, at, 'T0') == 'Association uncertain'
    assert scan(m, at, 'T1') == 'Association uncertain'
    assert all(p['employee'] is None for p in people)
    assert m.occupancy('vault') == 0
    for p in people: m.cross(p, 'ENTRY', at)
    assert m.occupancy('vault') == 3


def test_two_individually_scanned_credentials(env):
    m, store, at = env
    one = person(m, at, 1)
    scan(m, at, 'T0'); one['scanning'] = False
    two = person(m, at, 2)
    scan(m, at, 'T1')
    assert one['employee'] == 'E0' and two['employee'] == 'E1'


def test_duplicate_expired_unauthorized_revoked(env):
    m, store, at = env
    person(m, at)
    scan(m, at)
    assert scan(m, at+timedelta(seconds=1)) == 'Duplicate RFID read'
    employee = store.configs('employees')[1]
    employee['expires'] = '2020-01-01'; store.save('employees', employee)
    assert scan(m, at, 'T1') == 'Expired RFID'
    employee['expires'] = ''; employee['zones'] = []; store.save('employees', employee)
    assert scan(m, at, 'T1') == 'Duplicate RFID read'
    assert store.credential('T1', 'vault', at)[0] == 'Registered but unauthorized'
    employee['revoked'] = True; store.save('employees', employee)
    assert store.credential('T1', 'vault', at)[0] == 'Revoked RFID'


def test_approach_without_entry(env):
    m, store, at = env
    person(m, at); scan(m, at)
    assert not store.rows('visits') and m.occupancy('vault') == 0


def test_normal_exit_and_reentry(env):
    m, store, at = env
    p = person(m, at); scan(m, at)
    first = m.cross(p, 'ENTRY', at)
    m.cross(p, 'EXIT', at+timedelta(seconds=5))
    assert m.occupancy('vault') == 0
    # Repeated exit must not decrement or invent a second exit.
    m.cross(p, 'EXIT', at+timedelta(seconds=6))
    assert m.occupancy('vault') == 0
    second = m.cross(p, 'ENTRY', at+timedelta(seconds=10))
    assert first != second and len(store.rows('visits')) == 2


def test_dwell_minimum_maximum_rules(env):
    m, store, at = env
    p = person(m, at); m.cross(p, 'ENTRY', at)
    m.evaluate('tick', p, at)
    m.evaluate('tick', p, at+timedelta(seconds=16))
    m.evaluate('tick', p, at+timedelta(seconds=901))
    for i in (2, 3): m.cross(person(m, at, i), 'ENTRY', at)
    m.evaluate('tick', p, at+timedelta(seconds=902))
    ids = {r['rule_id'] for r in store.rows('violations')}
    assert {'vault-R03', 'vault-R04', 'vault-R05'} <= ids


def test_occlusion_track_change_and_unresolved_exit(env):
    m, store, at = env
    p = person(m, at); m.cross(p, 'ENTRY', at)
    m.lose(p, at+timedelta(seconds=10))
    assert m.occupancy('vault') == 1
    other = person(m, at+timedelta(seconds=11), 2)
    assert other['id'] != p['id']
    m.cross(other, 'EXIT', at+timedelta(seconds=12))
    assert m.occupancy('vault') == 0
    assert store.rows('visits')[0]['exit'] is None
    assert store.rows('visits')[0]['review'] == 1


def test_restart_preserves_occupancy(env):
    m, store, at = env
    p = person(m, at); m.cross(p, 'ENTRY', at)
    recovered = PersonMonitor(m.cfg, m.db, m.evidence)
    assert recovered.occupancy('vault') == 1
    assert store.rows('visits')[0]['exit'] is None
    assert store.rows('visits')[0]['review'] == 1


def test_camera_disconnect_recovery_deduplication(env):
    m, store, at = env
    p = person(m, at); m.cross(p, 'ENTRY', at)
    m.health('vault', 'Offline', at)
    m.health('vault', 'Offline', at)
    assert m.occupancy('vault') == 1
    assert len([v for v in store.rows('violations') if v['rule_id']=='vault-R07']) == 1
    m.health('vault', 'Live', at+timedelta(seconds=5))
    assert p['lost']


def test_multiple_exits(env):
    m, store, at = env
    people = [person(m, at, i) for i in range(3)]
    for p in people: m.cross(p, 'ENTRY', at)
    for p in people: m.cross(p, 'EXIT', at+timedelta(seconds=5))
    assert m.occupancy('vault') == 0
    assert all(v['exit'] for v in store.rows('visits'))


def test_manual_association_audited_and_not_retroactively_verified(env):
    m, store, at = env
    p = person(m, at); m.cross(p, 'ENTRY', at)
    m.manual_association(p['id'], 'T0', 'Reviewed scan-region evidence', 'operator')
    assert store.rows('visits')[0]['verification'] == 'UNVERIFIED'
    assert any(r['action']=='ASSOCIATION_CORRECTED' for r in store.rows('audit_logs'))


def test_duplicate_employee_assignment_rolls_back(env):
    m, store, at = env
    employee = store.configs('employees')[1]; employee['rfid'] = 'T0'
    with pytest.raises(ValueError): store.save('employees', employee)
    assert store.credential('T1', 'vault', at)[1]['employee_id'] == 'E1'


def test_rule_version_history_and_continuous_latch(env):
    m, store, at = env
    rule = next(r for r in store.configs('rules') if r['id']=='vault-R03')
    first = m.rules.evaluate('tick', 'vault', 'vault', None, {'occupancy': 3}, at)
    assert first
    assert not m.rules.evaluate('tick', 'vault', 'vault', None, {'occupancy': 3}, at+timedelta(seconds=60))
    rule['conditions'][0]['value'] = 4; store.save('rules', rule)
    with m.db.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM rule_versions WHERE rule_id=?', (rule['id'],)).fetchone()[0] == 2


def test_dynamic_camera_roundtrip(tmp_path):
    cfg = default_config()
    cfg['cameras']['branch'] = deepcopy(cfg['cameras']['entrance'])
    cfg['cameras']['branch']['type'] = 'disabled'
    cfg['cameras']['entrance'].update(ai_fps=4, timeout=7.0, auto_reconnect=False, name='Verification camera')
    cfg['roi']['branch'] = deepcopy(cfg['roi']['vault'])
    validate_config(cfg); save_config(tmp_path, cfg)
    assert load_config(tmp_path) == cfg


def test_missing_evidence_never_compliant(env):
    m, store, at = env
    p = person(m, at); scan(m, at)
    m.cross(p, 'ENTRY', at); m.cross(p, 'EXIT', at+timedelta(seconds=2))
    assert store.rows('visits')[0]['compliance'] != 'COMPLIANT'


def test_resolve_observed_exit_without_second_decrement(env):
    m, store, at = env
    p = person(m, at); sid = m.cross(p, 'ENTRY', at)
    m.lose(p, at+timedelta(seconds=5))
    other = person(m, at+timedelta(seconds=6), 2)
    m.cross(other, 'EXIT', at+timedelta(seconds=7))
    event = next(e for e in store.rows('tracking_events') if e['event']=='unresolved_exit')
    m.resolve_exit(sid, event['id'], 'Matched by recorded evidence', 'operator')
    assert m.occupancy('vault') == 0
    assert store.rows('visits')[0]['exit'] == (at+timedelta(seconds=7)).isoformat()
    with pytest.raises(ValueError): m.resolve_exit(sid, event['id'], 'Retry', 'operator')
