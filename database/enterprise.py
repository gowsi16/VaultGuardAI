"""Transactional configuration and individual audit repository."""
from copy import deepcopy
from datetime import datetime
import json
import uuid
from core.rules import validate_rule, default_rules, primary_rules


class EnterpriseStore:
    TABLES = {'zones', 'zone_transitions', 'configured_cameras', 'detection_regions',
              'employees', 'rfid_readers', 'rules'}
    json = staticmethod(lambda value: json.dumps(value, separators=(',', ':'), allow_nan=False))
    uid = staticmethod(lambda: uuid.uuid4().hex)

    def __init__(self, db):
        self.db = db

    def configs(self, table):
        if table not in self.TABLES:
            raise ValueError('Unsupported configuration table')
        with self.db.connect() as conn:
            rows = conn.execute(f'SELECT config FROM {table} ORDER BY id').fetchall()
        return [json.loads(r[0]) for r in rows]

    def save(self, table, value, actor='local administrator'):
        if table not in self.TABLES:
            raise ValueError('Unsupported configuration table')
        v = deepcopy(value)
        if not v.get('id') or len(v['id']) > 100 or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in v['id']):
            raise ValueError('ID must contain 1–100 letters, digits, underscores or hyphens.')
        with self.db.connect() as db:
            old_config = db.execute(f'SELECT config FROM {table} WHERE id=?', (v['id'],)).fetchone()
            if old_config:
                db.execute('INSERT INTO configuration_history VALUES (?,?,?,?)',
                    (self.uid(), table+'/'+v['id'], datetime.now().astimezone().isoformat(), old_config[0]))
            if table == 'zones' and not old_config and db.execute('SELECT COUNT(*) FROM zones WHERE enabled=1').fetchone()[0] >= 6:
                raise ValueError('At most six active zones are supported.')
            if table == 'configured_cameras':
                other = db.execute('SELECT id FROM configured_cameras WHERE zone_id=? AND id<>?', (v['zone_id'], v['id'])).fetchone()
                if other:
                    raise ValueError('Each zone can have exactly one assigned camera.')
            if table == 'rules':
                validate_rule(v)
                old = db.execute('SELECT version FROM rules WHERE id=?', (v['id'],)).fetchone()
                v['version'] = old[0] + 1 if old else 1
                db.execute('INSERT INTO rules VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                           'zone_id=excluded.zone_id,version=excluded.version,config=excluded.config',
                           (v['id'], v['zone_id'], v['version'], self.json(v)))
                db.execute('INSERT INTO rule_versions VALUES (?,?,?,?)',
                           (v['id'], v['version'], datetime.now().astimezone().isoformat(), self.json(v)))
            elif table == 'zones':
                if v.get('zone_type'):
                    assigned=db.execute('SELECT id FROM configured_cameras WHERE zone_id=?',(v['id'],)).fetchone()
                    camera=v.get('camera_id') or (assigned[0] if assigned else None)
                    if not camera:raise ValueError('Assign exactly one camera to the zone.')
                    v['camera_id']=camera
                    conflict=db.execute('SELECT c.zone_id FROM configured_cameras c JOIN zones z ON z.id=c.zone_id WHERE c.id=? AND c.zone_id<>? AND z.enabled=1',(camera,v['id'])).fetchone()
                    if conflict and v.get('enabled',True):raise ValueError('The camera already belongs to an active zone.')
                db.execute('INSERT INTO zones VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                           'name=excluded.name,enabled=excluded.enabled,config=excluded.config',
                           (v['id'], v['name'], bool(v['enabled']), self.json(v)))
                if v.get('zone_type'):
                    if assigned and assigned[0]!=camera:
                        previous=db.execute('SELECT config FROM configured_cameras WHERE id=?',(assigned[0],)).fetchone()
                        old=json.loads(previous[0]);old.update(zone_id=None,enabled=False)
                        db.execute('UPDATE configured_cameras SET zone_id=NULL,config=? WHERE id=?',(self.json(old),assigned[0]))
                    mapping=dict(id=camera,zone_id=v['id'],enabled=bool(v['enabled']),counts_crossings=v['zone_type'] in ('vault_entrance','branch_entrance'))
                    db.execute('INSERT INTO configured_cameras VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET zone_id=excluded.zone_id,config=excluded.config',(camera,v['id'],self.json(mapping)))
            elif table == 'employees':
                for key in ('issued', 'expires'):
                    if v.get(key):
                        datetime.fromisoformat(v[key])
                db.execute('INSERT INTO employees VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                           'name=excluded.name,active=excluded.active,config=excluded.config',
                           (v['id'], v['name'], bool(v['active']), self.json(v)))
                db.execute('DELETE FROM employee_zone_permissions WHERE employee_id=?', (v['id'],))
                for zone in v.get('zones', []):
                    db.execute('INSERT INTO employee_zone_permissions VALUES (?,?)', (v['id'], zone))
                uid = v.get('rfid', '').strip()
                db.execute('UPDATE rfid_credentials SET revoked=1 WHERE employee_id=? AND uid<>?', (v['id'], uid))
                if uid:
                    owner = db.execute('SELECT employee_id FROM rfid_credentials WHERE uid=?', (uid,)).fetchone()
                    if owner and owner[0] != v['id']:
                        raise ValueError('RFID is already registered to another employee; historical ownership is retained.')
                    db.execute('INSERT INTO rfid_credentials VALUES (?,?,?,?,?) ON CONFLICT(uid) DO UPDATE SET '
                               'issued=excluded.issued,expires=excluded.expires,revoked=excluded.revoked',
                               (uid, v['id'], v.get('issued', ''), v.get('expires', ''), bool(v.get('revoked', False))))
            elif table == 'zone_transitions':
                db.execute('INSERT INTO zone_transitions VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                           'source=excluded.source,destination=excluded.destination,config=excluded.config',
                           (v['id'], v['source'], v['destination'], self.json(v)))
            elif table == 'detection_regions':
                from config import _points
                _points('line' if v['kind'] in ('entry_line', 'exit_line', 'direction','line') else 'region', v['points'])
                db.execute('INSERT INTO detection_regions VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                           'camera_id=excluded.camera_id,kind=excluded.kind,config=excluded.config',
                           (v['id'], v['camera_id'], v['kind'], self.json(v)))
            else:
                db.execute(f'INSERT INTO {table} VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET '
                           'zone_id=excluded.zone_id,config=excluded.config', (v['id'], v['zone_id'], self.json(v)))
            if not getattr(self, '_seeding', False):
                db.execute('INSERT INTO audit_logs(time,action,reference) VALUES (?,?,?)',
                           (datetime.now().astimezone().isoformat(), 'CONFIG_SAVED', f'{actor}: {table}/{v["id"]}'))
        return v

    def assign_camera_zones(self, assignments, enabled_map=None, actor='local administrator'):
        seen = {}
        for camera_id, zone_id in assignments.items():
            if zone_id:
                if zone_id in seen:
                    raise ValueError('Each zone can have exactly one assigned camera.')
                seen[zone_id] = camera_id
        with self.db.connect() as db:
            zones = {row[0]: json.loads(row[1]) for row in db.execute('SELECT id, config FROM zones').fetchall()}
            for zone_id in seen:
                if zone_id not in zones:
                    raise ValueError(f'Unknown zone: {zone_id}')
            for camera_id, zone_id in assignments.items():
                enabled = enabled_map.get(camera_id, True) if enabled_map is not None else True
                zone_cfg = zones.get(zone_id, {})
                counts = zone_cfg.get('zone_type') in ('vault_entrance', 'branch_entrance') if zone_cfg.get('zone_type') else (zone_id != 'vault')
                mapping = dict(id=camera_id, zone_id=zone_id or None, enabled=bool(enabled and zone_id), counts_crossings=bool(counts))
                db.execute('INSERT INTO configured_cameras VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET zone_id=excluded.zone_id,config=excluded.config',
                           (camera_id, zone_id or None, self.json(mapping)))
            for zone_id, camera_id in seen.items():
                zone_cfg = deepcopy(zones[zone_id])
                if zone_cfg.get('camera_id') != camera_id:
                    zone_cfg['camera_id'] = camera_id
                    db.execute('UPDATE zones SET config=? WHERE id=?', (self.json(zone_cfg), zone_id))
            db.execute('INSERT INTO audit_logs(time,action,reference) VALUES (?,?,?)',
                       (datetime.now().astimezone().isoformat(), 'CONFIG_SAVED', f'{actor}: configured_cameras'))

    def remove_cameras(self, camera_ids, actor='local administrator'):
        ids = [cid for cid in camera_ids if cid]
        if not ids:
            return
        with self.db.connect() as db:
            zones = {row[0]: json.loads(row[1]) for row in db.execute('SELECT id, config FROM zones').fetchall()}
            for zone_id, zone_cfg in zones.items():
                if zone_cfg.get('camera_id') in ids:
                    zone_cfg['camera_id'] = ''
                    db.execute('UPDATE zones SET config=? WHERE id=?', (self.json(zone_cfg), zone_id))
            for cid in ids:
                db.execute('DELETE FROM detection_regions WHERE camera_id=?', (cid,))
                db.execute('DELETE FROM configured_cameras WHERE id=?', (cid,))
            db.execute('INSERT INTO audit_logs(time,action,reference) VALUES (?,?,?)',
                       (datetime.now().astimezone().isoformat(), 'CONFIG_SAVED', f'{actor}: removed_cameras:{",".join(sorted(ids))}'))

    def seed(self, cfg):
        self._seeding = True
        existing_zones = {z['id'] for z in self.configs('zones')}
        for id_, name, vault in [('vault', 'Vault Room', True), ('entrance', 'Vault Entrance', False), ('branch', 'Branch Entrance', False)]:
            if id_ not in existing_zones:
                self.save('zones', dict(id=id_, name=name, enabled=True, vault=vault))
            for rule in default_rules(id_):
                if not vault and rule['name'] in ('Maximum occupancy', 'Minimum occupancy', 'Unverified entry', 'Possible tailgating', 'Dwell exceeded'):
                    rule['enabled'] = False
                if not any(r['id'] == rule['id'] for r in self.configs('rules')):
                    self.save('rules', rule)
            for rule in primary_rules(dict(id=id_, zone_type='vault_inside' if vault else 'vault_entrance')):
                if not any(r['id'] == rule['id'] for r in self.configs('rules')):
                    self.save('rules', rule)
        taken = set()
        for name in cfg['cameras']:
            zone_id = name if name in ('vault', 'entrance', 'branch') and name not in taken else next((z for z in ('entrance', 'vault', 'branch') if z not in taken), None)
            if zone_id:
                taken.add(zone_id)
            self.save('configured_cameras', dict(id=name, zone_id=zone_id))
        for source, destination in [('branch', 'entrance'), ('entrance', 'vault'), ('vault', 'entrance'), ('entrance', 'branch')]:
            self.save('zone_transitions', dict(id=f'{source}-{destination}', source=source, destination=destination, minimum=0, maximum=60, allowed=True))
        self._seeding = False

    def credential(self, uid, zone, at):
        with self.db.connect() as db:
            tag = db.execute('SELECT * FROM tag_registry WHERE uid=?', (uid,)).fetchone()
            if tag:
                return ('Registered and authorized' if tag['enabled'] else 'Revoked RFID'), dict(employee_id=None, name='')
            row = db.execute('SELECT c.*,e.name,e.active,e.config FROM rfid_credentials c JOIN employees e '
                             'ON e.id=c.employee_id WHERE uid=?', (uid,)).fetchone()
            allowed = bool(row and db.execute('SELECT 1 FROM employee_zone_permissions WHERE employee_id=? AND zone_id=?', (row['employee_id'], zone)).fetchone())
            z = db.execute('SELECT config FROM zones WHERE id=?', (zone,)).fetchone()
        if not row:
            return 'Unknown RFID', None
        employee = dict(row)
        if row['revoked']:
            status = 'Revoked RFID'
        elif row['expires'] and row['expires'][:10] < at.date().isoformat():
            status = 'Expired RFID'
        elif row['issued'] and row['issued'][:10] > at.date().isoformat():
            status = 'Registered but unauthorized'
        elif not row['active'] or not allowed or (z and json.loads(z[0]).get('vault') and not json.loads(row['config']).get('vault_access')):
            status = 'Registered but unauthorized'
        else:
            status = 'Registered and authorized'
        return status, employee

    def register_tag(self, uid, label='', enabled=True):
        if not isinstance(uid, str) or not uid.strip() or len(uid)>256:
            raise ValueError('A tag reference of 1–256 characters is required.')
        uid = uid.strip()
        with self.db.connect() as conn:
            conn.execute('INSERT OR IGNORE INTO rfid_credentials(uid,employee_id,revoked) VALUES (?,NULL,0)', (uid,))
            conn.execute('INSERT INTO tag_registry VALUES (?,?,?) ON CONFLICT(uid) DO UPDATE SET label=excluded.label,enabled=excluded.enabled', (uid,label,bool(enabled)))
        self.db.audit('TAG_REGISTERED', uid)

    def rollback_rule(self, rule_id, version):
        with self.db.connect() as conn:
            row = conn.execute('SELECT config FROM rule_versions WHERE rule_id=? AND version=?', (rule_id,version)).fetchone()
        if not row:
            raise ValueError('Rule version not found.')
        return self.save('rules', json.loads(row[0]))

    def rows(self, table, limit=1000):
        if table not in {'journeys', 'visits', 'violations', 'rfid_reads', 'tracking_events', 'rule_evaluations', 'audit_logs', 'evidence_records', 'combined_sessions', 'rfid_presence'}:
            raise ValueError('Unsupported audit table')
        with self.db.connect() as db:
            return [dict(r) for r in db.execute(f'SELECT * FROM {table} ORDER BY rowid DESC LIMIT ?', (limit,))]

    def visit_history(self, search='', start='', end='', zone='', compliance='', minimum='', maximum='', violation=''):
        query = """SELECT v.*,COALESCE(e.name,'') AS employee_name,
          (SELECT COUNT(*) FROM violations a WHERE a.visit_id=v.id) AS violation_count
          FROM visits v LEFT JOIN employees e ON e.id=v.employee_id
          WHERE substr(v.entry,1,10) BETWEEN ? AND ?
          AND instr(lower(v.id || ' ' || v.journey_id || ' ' || COALESCE(v.employee_id,'') || ' ' ||
              COALESCE(e.name,'') || ' ' || COALESCE(v.credential,'') || ' ' || v.compliance),lower(?))>0"""
        args = [start, end or '9999-12-31', search]
        for field, value in [('zone_id',zone), ('compliance',compliance)]:
            if value:
                query += f' AND v.{field}=?'; args.append(value)
        for op, value in [('>=',minimum), ('<=',maximum)]:
            if value:
                query += f' AND v.dwell {op} ?'; args.append(float(value))
        if violation:
            query += ' AND EXISTS (SELECT 1 FROM violations a LEFT JOIN rules r ON r.id=a.rule_id WHERE a.visit_id=v.id AND instr(lower(COALESCE(r.config,a.expected)),lower(?))>0)'
            args.append(violation)
        with self.db.connect() as conn:
            return [dict(r) for r in conn.execute(query + ' ORDER BY v.entry DESC LIMIT 1000', args)]

    def resolve(self, alert, remarks, actor, resolved=False):
        if not actor.strip() or not remarks.strip():
            raise ValueError('Operator and remarks are required.')
        with self.db.connect() as db:
            db.execute('UPDATE violations SET status=?,remarks=? WHERE id=?', ('RESOLVED' if resolved else 'ACKNOWLEDGED', remarks, alert))
            db.execute('INSERT INTO audit_logs(time,action,reference) VALUES (?,?,?)',
                       (datetime.now().astimezone().isoformat(), 'ALERT_RESOLVED' if resolved else 'ALERT_ACKNOWLEDGED', self.json(dict(id=alert, actor=actor, remarks=remarks))))
