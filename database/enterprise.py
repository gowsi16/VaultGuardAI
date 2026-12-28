"""Transactional configuration and individual audit repository."""
from copy import deepcopy
from datetime import datetime
import json
import uuid
from core.rules import validate_rule, default_rules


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
                db.execute('INSERT INTO zones VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                           'name=excluded.name,enabled=excluded.enabled,config=excluded.config',
                           (v['id'], v['name'], bool(v['enabled']), self.json(v)))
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
                _points('line' if v['kind'] in ('entry_line', 'exit_line', 'direction') else 'region', v['points'])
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

    def seed(self, cfg):
        if self.configs('zones'):
            return
        self._seeding = True
        for id_, name, vault in [('vault', 'Vault Room', True), ('entrance', 'Vault Entrance', False), ('branch', 'Branch Entrance', False)]:
            self.save('zones', dict(id=id_, name=name, enabled=True, vault=vault))
            for rule in default_rules(id_):
                if not vault and rule['name'] in ('Maximum occupancy', 'Minimum occupancy', 'Unverified entry', 'Possible tailgating', 'Dwell exceeded'):
                    rule['enabled'] = False
                self.save('rules', rule)
        for name in cfg['cameras']:
            self.save('configured_cameras', dict(id=name, zone_id=name if name in ('vault', 'entrance', 'branch') else 'branch'))
        for source, destination in [('branch', 'entrance'), ('entrance', 'vault'), ('vault', 'entrance'), ('entrance', 'branch')]:
            self.save('zone_transitions', dict(id=f'{source}-{destination}', source=source, destination=destination, minimum=0, maximum=60, allowed=True))
        self._seeding = False

    def credential(self, uid, zone, at):
        with self.db.connect() as db:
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

    def rows(self, table, limit=1000):
        if table not in {'journeys', 'visits', 'violations', 'rfid_reads', 'tracking_events', 'rule_evaluations', 'audit_logs', 'evidence_records'}:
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
