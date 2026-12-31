"""Declarative predicates only: no Python expressions or executable configuration."""
from datetime import datetime, time
import operator

OPERATORS = {'Equal to': operator.eq, 'Not equal to': operator.ne,
             'Greater than': operator.gt, 'Less than': operator.lt,
             'Greater than or equal to': operator.ge, 'Less than or equal to': operator.le}
FIELDS = ('person_count', 'occupancy', 'dwell', 'rfid_valid', 'card_visible', 'face_visible',
          'credential_shortage', 'approaching', 'scanning', 'restricted', 'tracking_lost',
          'camera_offline', 'reader_offline', 'unverified', 'unauthorized_movement')
FIELDS += ('card_available', 'face_available', 'extra_credentials', 'association_uncertain',
           'presence_lost', 'occupancy_mismatch', 'model_unavailable', 'monitoring_gap')
FIELDS += ('rfid_outside_region','multiple_cards','credential_reuse','incomplete_evidence',
           'repeated_entries','outside_hours','after_closing','missing_exit','camera_frozen',
           'low_storage','recording_failure','inference_failure','startup_occupied','coverage_uncertain')
TRIGGERS = ('tick', 'person_detected', 'person_approaching', 'person_entered', 'person_exited',
            'person_count_changed', 'rfid_detected', 'rfid_missing', 'rfid_invalid',
            'id_card_visible', 'id_card_missing', 'face_visible', 'face_missing',
            'dwell_time_exceeded', 'camera_disconnected', 'reader_disconnected',
            'unauthorized_movement', 'tracking_lost')
ACTIONS = ('notification', 'warning', 'critical', 'sound', 'snapshot', 'video', 'violation', 'review')


def validate_rule(rule):
    if rule['trigger'] not in TRIGGERS or rule['logic'] not in ('AND', 'OR'):
        raise ValueError('Select a supported trigger and AND/OR condition mode.')
    if not rule.get('conditions'):
        raise ValueError('At least one condition is required.')
    for c in rule['conditions']:
        if c['field'] not in FIELDS or c['operator'] not in (*OPERATORS, 'Present', 'Missing', 'Inside ROI', 'Outside ROI'):
            raise ValueError('Unsupported condition.')
    for key in ('duration', 'grace', 'cooldown'):
        if not isinstance(rule[key], (int, float)) or not 0 <= rule[key] <= 31536000:
            raise ValueError('Durations must be between zero and one year.')
    if not rule['actions'] or any(a not in ACTIONS for a in rule['actions']):
        raise ValueError('Select at least one supported action.')
    if rule['severity'] not in ('Information', 'Warning', 'High', 'Critical'):
        raise ValueError('Invalid severity.')
    schedule = rule.get('schedule', {})
    for key in ('start', 'end'):
        time.fromisoformat(schedule.get(key, '00:00' if key == 'start' else '23:59:59'))
    if any(d not in range(7) for d in schedule.get('days', list(range(7)))):
        raise ValueError('Schedule weekdays must be 0 through 6.')


def matches(condition, context):
    field, op = condition['field'], condition['operator']
    value = context.get(field)
    if op in ('Present', 'Inside ROI'):
        return value is not None and bool(value)
    if op in ('Missing', 'Outside ROI'):
        return value is not None and not bool(value)
    if value is None:
        return False  # unavailable evidence is never asserted to be an observed absence
    try:
        return OPERATORS[op](value, condition.get('value'))
    except TypeError:
        return False


def scheduled(rule, at):
    s = rule.get('schedule', {})
    if at.weekday() not in s.get('days', list(range(7))):
        return False
    start = time.fromisoformat(s.get('start', '00:00'))
    end = time.fromisoformat(s.get('end', '23:59:59'))
    current = at.time().replace(tzinfo=None)
    return start <= current <= end if start <= end else current >= start or current <= end


class RuleEngine:
    def __init__(self, store):
        self.store = store
        self.reload()

    def reload(self):
        self.configured = self.store.configs('rules')
        with self.store.db.connect() as db:
            self.active_keys = {r[0] for r in db.execute('SELECT key FROM rule_latches')}

    def evaluate(self, event, zone, camera, journey, context, at):
        fired = []
        for rule in self.configured:
            if not rule['enabled'] or rule['zone_id'] != zone or rule.get('camera_id') not in ('', camera):
                continue
            if rule['trigger'] not in ('tick', event):
                continue
            checks = [matches(c, context) for c in rule['conditions']]
            matched = scheduled(rule, at) and (all(checks) if rule['logic'] == 'AND' else any(checks))
            zone_scope = all(c['field'] in ('occupancy', 'person_count', 'credential_shortage') for c in rule['conditions'])
            key = '|'.join((rule['id'], str(rule['version']), zone if zone_scope else journey or camera or zone))
            if not matched and key not in self.active_keys:
                continue
            with self.store.db.connect() as db:
                latch = db.execute('SELECT * FROM rule_latches WHERE key=?', (key,)).fetchone()
                if not matched:
                    db.execute('DELETE FROM rule_latches WHERE key=?', (key,))
                    self.active_keys.discard(key)
                    continue
                if not latch:
                    db.execute('INSERT INTO rule_latches VALUES (?,?,NULL)', (key, at.isoformat()))
                    self.active_keys.add(key)
                    since, already = at, None
                else:
                    since, already = datetime.fromisoformat(latch['since']), latch['fired']
                if already or (at - since).total_seconds() < rule['duration'] + rule['grace']:
                    continue
                # One firing per continuous violation; cooldown also spans clear/recur cycles.
                last = db.execute('SELECT time FROM rule_evaluations WHERE rule_id=? AND '
                                  'journey_id IS ? AND matched=1 ORDER BY time DESC LIMIT 1',
                                  (rule['id'], journey)).fetchone()
                if last and (at - datetime.fromisoformat(last[0])).total_seconds() < rule['cooldown']:
                    continue
                db.execute('UPDATE rule_latches SET fired=? WHERE key=?', (at.isoformat(), key))
                db.execute('INSERT INTO rule_evaluations VALUES (?,?,?,?,?,?,?)',
                           (self.store.uid(), at.isoformat(), rule['id'], rule['version'], journey, 1,
                            self.store.json(context)))
            fired.append(rule)
        return fired

    def test(self, rule, context, at):
        """Pure preview: does not write evaluations, latches, alerts or evidence."""
        validate_rule(rule)
        checks = [matches(c, context) for c in rule['conditions']]
        return scheduled(rule, at) and (all(checks) if rule['logic'] == 'AND' else any(checks))


def phase2_rules(zone):
    names = ['Person Approaching', 'Face Not Visible', 'ID Card Not Visible', 'RFID Missing',
        'RFID Present but Card Hidden', 'Card Visible but RFID Missing', 'Extra RFID Credentials',
        'RFID Outside Relevant Region', 'Multiple Cards Associated with One Person',
        'Uncertain RFID Association', 'RFID Reuse', 'Entry Without Complete Evidence',
        'Exit RFID Evidence Missing', 'RFID Presence Lost Inside', 'RFID and Person Count Mismatch',
        'Single Person Inside', 'Maximum Occupancy Exceeded', 'Excessive Dwell Time',
        'Repeated Vault Entry', 'Outside Operating Hours', 'Person Remaining After Closing',
        'Missing Exit', 'Camera Disconnected', 'Camera Frozen', 'Camera Covered or Obstructed',
        'RFID Reader Disconnected', 'Low Storage', 'Recording Failure', 'AI Inference Failure',
        'Occupied During Startup', 'Occupancy Mismatch', 'Unexpected Shutdown or Monitoring Gap',
        'RFID Reader Coverage Uncertain', 'Required Detection Model Unavailable']
    def c(field, op='Equal to', value=True):
        return dict(field=field, operator=op, value=value)
    supported = {
        1: ('person_approaching', [c('approaching')]),
        2: ('tick', [c('scanning'), c('face_available'), c('face_visible', value=False)]),
        3: ('tick', [c('scanning'), c('card_available'), c('card_visible', value=False)]),
        4: ('person_entered', [c('rfid_valid', value=False)]),
        5: ('tick', [c('scanning'), c('card_available'), c('rfid_valid'), c('card_visible', value=False)]),
        6: ('tick', [c('scanning'), c('card_visible'), c('rfid_valid', value=False)]),
        7: ('tick', [c('extra_credentials', 'Greater than', 0)]),
        8: ('rfid_detected',[c('rfid_outside_region')]),
        9: ('rfid_detected',[c('multiple_cards')]),
        10: ('tick', [c('association_uncertain')]),
        11: ('rfid_detected',[c('credential_reuse')]),
        12: ('person_entered',[c('incomplete_evidence')]),
        13: ('person_exited', [c('rfid_valid', value=False)]),
        14: ('tick', [c('presence_lost')]),
        15: ('person_entered', [c('credential_shortage', 'Greater than', 0)]),
        16: ('tick', [c('occupancy', 'Less than', 2), c('occupancy', 'Greater than', 0)]),
        17: ('tick', [c('occupancy', 'Greater than', 4)]),
        18: ('tick', [c('dwell', 'Greater than', 600)]),
        19: ('person_entered',[c('repeated_entries','Greater than',1)]),
        20: ('person_entered',[c('outside_hours')]),
        21: ('tick',[c('after_closing'),c('occupancy','Greater than',0)]),
        22: ('tick',[c('missing_exit')]),
        23: ('camera_disconnected', [c('camera_offline')]),
        24: ('camera_disconnected',[c('camera_frozen')]),
        26: ('reader_disconnected', [c('reader_offline')]),
        27: ('tick',[c('low_storage')]),
        28: ('tick',[c('recording_failure')]),
        29: ('tick',[c('inference_failure')]),
        30: ('tick',[c('startup_occupied')]),
        31: ('tick', [c('occupancy_mismatch')]),
        32: ('tick', [c('monitoring_gap')]),
        33: ('rfid_detected',[c('coverage_uncertain')]),
        34: ('tick', [c('model_unavailable')]),
    }
    for n, name in enumerate(names, 1):
        trigger, conditions = supported.get(n, ('tick', [c('unverified')]))
        yield dict(id=f"phase2-{zone['id']}-R{n:02}", name=name, description=name,
            why='Preserve an auditable record of the configured monitoring condition.',
            zone_id=zone['id'], camera_id='', trigger=trigger, logic='AND', conditions=conditions,
            duration=3 if n==31 else 0, grace=0, cooldown=0 if n==16 else 30,
            severity='Warning', actions=['notification', 'snapshot', 'violation'], evidence=True,
            schedule={}, enabled=n in supported and n!=13 and (n not in (4,12,15,16,17,18,19,20,21,22) or zone.get('zone_type')=='vault_entrance'),
            primary=False, rule_group='Legacy',
            availability='Available' if n in supported else 'Unavailable: required observation not implemented')


def default_rules(zone):
    specifications = [
        ('RFID missing', 'tick', 'scanning', 'Equal to', True, 15, 'Warning',
         [{'field': 'rfid_valid', 'operator': 'Equal to', 'value': False}]),
        ('Unverified entry', 'person_entered', 'unverified', 'Equal to', True, 0, 'Critical', []),
        ('Maximum occupancy', 'tick', 'occupancy', 'Greater than', 2, 0, 'High', []),
        ('Minimum occupancy', 'tick', 'occupancy', 'Less than', 2, 15, 'Warning',
         [{'field': 'occupancy', 'operator': 'Greater than', 'value': 0}]),
        ('Dwell exceeded', 'tick', 'dwell', 'Greater than', 900, 0, 'High', []),
        ('Possible tailgating', 'person_entered', 'credential_shortage', 'Greater than', 0, 0, 'High', []),
        ('Camera offline', 'camera_disconnected', 'camera_offline', 'Equal to', True, 0, 'High', []),
        ('Reader offline', 'reader_disconnected', 'reader_offline', 'Equal to', True, 0, 'High', []),
        ('Restricted region', 'tick', 'restricted', 'Equal to', True, 0, 'High', []),
        ('Unauthorized movement', 'unauthorized_movement', 'unauthorized_movement', 'Equal to', True, 0, 'High', []),
        ('Invalid RFID', 'rfid_invalid', 'rfid_valid', 'Equal to', False, 0, 'High', []),
    ]
    for n, (name, trigger, field, op, value, grace, severity, extra) in enumerate(specifications):
        yield dict(id=f'{zone}-R{n+1:02}', name=name, description=name, zone_id=zone,
                   camera_id='', trigger=trigger, logic='AND', conditions=[dict(field=field, operator=op, value=value)] + extra,
                   duration=0, grace=grace, cooldown=30, severity=severity,
                   actions=['violation', 'snapshot'], evidence=True, schedule={}, enabled=True,
                   primary=False, rule_group='Legacy')


def primary_rules(zone):
    """The one-definition-per-type vault catalog used for new configuration."""
    specs = [
        ('RFID Missing at Entry','person_entered',[c for c in ({'field':'rfid_valid','operator':'Equal to','value':False},)]),
        ('Extra RFID Detected','tick',[{'field':'extra_credentials','operator':'Greater than','value':0}]),
        ('RFID Association Uncertain','tick',[{'field':'association_uncertain','operator':'Equal to','value':True}]),
        ('RFID Reuse','rfid_detected',[{'field':'credential_reuse','operator':'Equal to','value':True}]),
        ('RFID Presence Lost Inside','tick',[{'field':'presence_lost','operator':'Equal to','value':True}]),
        ('RFID and Person Count Mismatch','tick',[{'field':'occupancy_mismatch','operator':'Equal to','value':True}]),
        ('Single Person Inside','tick',[{'field':'occupancy','operator':'Equal to','value':1}]),
        ('Maximum Occupancy Exceeded','tick',[{'field':'occupancy','operator':'Greater than','value':4}]),
        ('Excessive Dwell Time','tick',[{'field':'dwell','operator':'Greater than','value':600}]),
        ('Outside Operating Hours','person_entered',[{'field':'outside_hours','operator':'Equal to','value':True}]),
        ('Person Remaining After Closing','tick',[{'field':'after_closing','operator':'Equal to','value':True},{'field':'occupancy','operator':'Greater than','value':0}]),
        ('Missing Exit','tick',[{'field':'missing_exit','operator':'Equal to','value':True}]),
        ('Occupied During Startup','tick',[{'field':'startup_occupied','operator':'Equal to','value':True}]),
        ('Occupancy Mismatch','tick',[{'field':'occupancy_mismatch','operator':'Equal to','value':True}]),
        ('Monitoring Gap','tick',[{'field':'monitoring_gap','operator':'Equal to','value':True}]),
        ('Entry Evidence Incomplete','person_entered',[{'field':'incomplete_evidence','operator':'Equal to','value':True}]),
    ]
    for n, (name, trigger, conditions) in enumerate(specs, 1):
        yield dict(id=f"primary-{zone['id']}-R{n:02}", name=name, description=name,
            why='Primary vault monitoring rule.', zone_id=zone['id'], camera_id='', trigger=trigger,
            logic='AND', conditions=conditions, duration=3 if n in (6,14) else 0, grace=0,
            cooldown=30, severity='Warning', actions=['notification','violation'], evidence=True,
            schedule={}, enabled=zone.get('zone_type') in ('vault_inside','vault_entrance') or zone.get('id')=='vault',
            primary=True, rule_group='Primary', availability='Available')
