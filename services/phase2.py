"""Phase 2 configuration contracts and safe defaults.

This module contains no hardware assumptions.  Physical RFID adapters must
implement the existing Reader protocol and be selected explicitly by config.
"""
from dataclasses import dataclass, asdict
from typing import Any


@dataclass
class ZoneConfig:
    id: str
    name: str
    zone_type: str
    camera_id: str
    rfid_reader_id: str = ''
    enabled: bool = True


@dataclass
class CameraConfig:
    id: str
    name: str
    source: str = 'disabled'
    url: str = ''
    substream_url: str = ''
    zone_id: str = ''
    enabled: bool = False
    inference_fps: int = 5
    preview_resolution: tuple[int, int] = (1280, 720)
    inference_resolution: int = 640
    reconnect_seconds: float = 3.0
    timeout_seconds: float = 3.0


@dataclass
class RfidConfig:
    id: str
    name: str
    zone_id: str
    type: str = 'unconfigured'
    enabled: bool = False
    duplicate_suppression_seconds: float = 2.0
    presence_timeout_seconds: float = 15.0


def default_phase2_config() -> dict[str, Any]:
    zones = [
        ZoneConfig('vault-room', 'Vault Room', 'vault_inside', 'camera-1', 'rfid-vault'),
        ZoneConfig('vault-entrance', 'Vault Entrance', 'vault_entrance', 'camera-2', 'rfid-entrance'),
        ZoneConfig('branch-entrance', 'Branch Entrance', 'branch_entrance', 'camera-3'),
    ]
    cameras = [CameraConfig(f'camera-{i}', f'Camera {i}', zone_id=z.id, enabled=False)
               for i, z in enumerate(zones, 1)]
    readers = [RfidConfig('rfid-vault', 'Inside Vault Reader', 'vault-room'),
               RfidConfig('rfid-entrance', 'Vault Entrance Reader', 'vault-entrance')]
    return {'zones': [asdict(z) for z in zones], 'cameras': [asdict(c) for c in cameras],
            'rfid_readers': [asdict(r) for r in readers],
            'recording': {'pre_event_seconds': 5, 'post_event_seconds': 10},
            'occupancy': {'minimum': 2, 'maximum': 4},
            'schedule': {'start': '08:00', 'end': '20:00'}}


def validate_phase2_config(config: dict[str, Any]) -> None:
    zones = config.get('zones', [])
    cameras = config.get('cameras', [])
    if len(zones) > 6 or len(cameras) > 6:
        raise ValueError('Phase 2 supports at most six zones and six cameras.')
    active = [z['camera_id'] for z in zones if z.get('enabled', True)]
    if len(active) != len(set(active)):
        raise ValueError('Each active camera may belong to only one zone.')
    if any(not z.get('camera_id') for z in zones):
        raise ValueError('Every zone requires exactly one assigned camera.')
    camera_ids = {c['id'] for c in cameras}
    if len(camera_ids) != len(cameras) or len({z['id'] for z in zones}) != len(zones):
        raise ValueError('Camera and zone IDs must be unique.')
    if any(z['camera_id'] not in camera_ids for z in zones):
        raise ValueError('Assigned camera does not exist.')


def activate_phase2(cfg, db):
    """Select the new application workflow; legacy services remain usable for old records."""
    from database.enterprise import EnterpriseStore
    store = EnterpriseStore(db)
    store.seed(cfg)
    cfg['_phase2'] = True
    with db.connect() as conn:
        initialized = conn.execute("SELECT 1 FROM application_settings WHERE name='phase2.initialized'").fetchone()
    if initialized:
        return
    types = {'vault': 'vault_inside', 'entrance': 'vault_entrance', 'branch': 'branch_entrance'}
    for zone in store.configs('zones'):
        if zone['id'] in types:
            zone.setdefault('zone_type', types[zone['id']])
            if zone['id'] == 'entrance':
                zone.setdefault('occupancy_zone', 'vault')
            store.save('zones', zone)
    # Configuration defaults only: never insert observations or fabricated reads.
    for reader, name, zone in [('inside-reader', 'Inside Vault Reader', 'vault'),
                               ('entrance-reader', 'Vault Entrance Reader', 'entrance')]:
        if not any(r['id'] == reader for r in store.configs('rfid_readers')):
            store.save('rfid_readers', dict(id=reader, name=name, zone_id=zone, type='sdk',
                enabled=False, presence_timeout=15, duplicate_seconds=2, reconnect_seconds=3,
                manufacturer='', model='', sdk_location='', camera_id=''))
    from core.rules import phase2_rules
    for zone in store.configs('zones'):
        for rule in phase2_rules(zone):
            store.save('rules', rule)
    with db.connect() as conn:
        conn.execute("INSERT INTO application_settings VALUES ('phase2.initialized','true')")


def combined_cross(conn, store, zone, direction, at, occupancy, visit=None):
    """Update combined counters inside the SAME transaction as the physical ledger."""
    session = conn.execute('SELECT * FROM combined_sessions WHERE zone_id=? AND end IS NULL', (zone,)).fetchone()
    if direction == 'ENTRY' and session is None:
        sid = 'VLT-' + at.strftime('%Y%m%d') + '-' + store.uid()[:12]
        conn.execute('INSERT INTO combined_sessions(id,zone_id,start,status) VALUES (?,?,?,?)',
                     (sid, zone, at.isoformat(), 'ACTIVE'))
    elif session is not None:
        sid = session['id']
    else:
        return
    column = 'entries' if direction == 'ENTRY' else 'exits'
    conn.execute(f'UPDATE combined_sessions SET {column}={column}+1,peak=MAX(peak,?) WHERE id=?', (occupancy, sid))
    if visit and direction == 'ENTRY':
        conn.execute('INSERT INTO visit_sessions VALUES (?,?)', (visit, sid))
    if direction == 'EXIT' and occupancy == 0:
        conn.execute("UPDATE combined_sessions SET end=?,status='COMPLETED' WHERE id=?", (at.isoformat(), sid))


def reconcile(monitor, zone, value, reason, operator, at=None):
    """A correction changes the baseline, never the physical observation ledger."""
    from datetime import datetime
    at = at or datetime.now().astimezone()
    if type(value) is not int or value < 0 or not reason.strip() or not operator.strip():
        raise ValueError('A nonnegative count, reason and operator are required.')
    if zone not in monitor.zones:
        raise ValueError('Unknown zone.')
    with monitor.db.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        delta = conn.execute("SELECT COALESCE(SUM(CASE direction WHEN 'ENTRY' THEN 1 WHEN 'EXIT' THEN -1 ELSE 0 END),0) FROM occupancy_events WHERE zone_id=?", (zone,)).fetchone()[0]
        base = conn.execute('SELECT value FROM application_settings WHERE name=?', ('occupancy.offset.'+zone,)).fetchone()
        previous = delta + (int(base[0]) if base else 0)
        conn.execute('INSERT INTO phase2_manual_corrections VALUES (?,?,?,?,?,?,?,?)',
                     (monitor.store.uid(), 'occupancy:'+zone, str(previous), str(value), reason, operator, at.isoformat(), ''))
        conn.execute('INSERT INTO application_settings VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',
                     ('occupancy.offset.'+zone, str(value-delta)))
        conn.execute('INSERT INTO occupancy_baselines VALUES (?,?,1,?) ON CONFLICT(zone_id) DO UPDATE SET value=excluded.value,known=1,time=excluded.time',
                     (zone, value, at.isoformat()))
    return 'Occupancy reconciled; original crossing observations retained.'
