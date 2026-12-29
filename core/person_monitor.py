"""Individual journeys and physical crossing ledger, owned by the session worker."""
from datetime import datetime
import json
from copy import deepcopy
from collections import deque
import cv2

from database.enterprise import EnterpriseStore
from core.rules import RuleEngine
from engines.crossing_engine import CrossingEngine
from engines.entrance_engine import contains, center
from engines.quality_engine import crop
from engines.directional_lines import DirectionalLines


class PersonMonitor:
    def __init__(self, cfg, db, evidence):
        self.cfg, self.db, self.evidence = cfg, db, evidence
        self.phase2 = cfg.get('_phase2', False)
        self.store = EnterpriseStore(db)
        self.store.seed(cfg)
        self.rules = RuleEngine(self.store)
        self.tracks = {}
        self.crossings = {}
        self.crossing_config = {}
        self.last_reads = {}
        self.statuses = {}
        self.epoch = self.store.uid()
        self.clips = {}
        self.frames = {}
        self.action_event = lambda event: None
        self.reader_online = {}
        self.observed_counts = {}
        self.pending_evidence = []
        self.startup_checked = set()
        self.system_context={}
        self.next_storage_check=0
        self.reload()
        with db.connect() as conn:
            active = conn.execute('SELECT DISTINCT journey_id FROM visits WHERE exit IS NULL').fetchall()
            conn.execute("UPDATE visits SET review=1,compliance='REVIEW_REQUIRED' WHERE exit IS NULL")
            for row in active:
                conn.execute("UPDATE journeys SET tracking='TRACKING_LOST',review=1 WHERE id=?", (row[0],))
                self._event(conn, row[0], '', '', datetime.now().astimezone(), 'monitoring_gap', {})
            if self.phase2:
                conn.execute('UPDATE occupancy_baselines SET known=0')
                conn.execute("UPDATE combined_sessions SET status='RECOVERED' WHERE end IS NULL")

    def reload(self):
        self.rules.reload()
        if self.phase2:
            self.rules.configured = [r for r in self.rules.configured if r['id'].startswith('phase2-') and r.get('availability') == 'Available']
        self.zones = {v['id']: v for v in self.store.configs('zones')}
        camera_configs = self.store.configs('configured_cameras')
        self.cameras = {v['id']: v['zone_id'] for v in camera_configs if v.get('zone_id') and v.get('enabled',True)}
        self.counting = {v['id']: v.get('counts_crossings', True) for v in camera_configs}
        self.regions = self.store.configs('detection_regions')
        self.readers = {v['id']: v for v in self.store.configs('rfid_readers')}
        self.employees = {v['id']: v for v in self.store.configs('employees')}
        for camera, zone in self.cameras.items():
            if camera not in self.cfg['roi']:
                continue
            roi = deepcopy(self.cfg['roi'][camera])
            for region in self.regions:
                if region['camera_id'] == camera and region['kind'] in ('outside', 'inside', 'transition', 'line'):
                    roi[region['kind']] = region['points']
            lines = [r for r in self.regions if r['camera_id'] == camera and r['kind'] in ('entry_line', 'exit_line')]
            signature = self.store.json(dict(roi=roi, lines=lines, vault=self.zones.get(zone, {}).get('vault')))
            if self.crossing_config.get(camera) == signature:
                continue
            self.crossing_config[camera] = signature
            self.crossings.pop(camera, None)
            role = self.zones.get(zone, {}).get('zone_type')
            can_count = role in ('vault_entrance', 'branch_entrance') if self.phase2 else self.zones.get(zone, {}).get('vault')
            if 'line' in roi and 'outside' in roi and 'inside' in roi and can_count:
                config = deepcopy(self.cfg)
                config['roi']['vault'] = roi
                self.crossings[camera] = CrossingEngine(config)
            if lines and not self.phase2:
                self.crossings[camera] = DirectionalLines(lines, self.cfg['system']['track_loss_seconds'],
                    self.cfg['system']['hysteresis'], self.cfg['system']['crossing_frames'])

    def _event(self, conn, journey, camera, track, at, event, payload):
        event_id=self.store.uid()
        conn.execute('INSERT INTO tracking_events VALUES (?,?,?,?,?,?,?)',
                     (event_id, journey, camera, str(track), at.isoformat(), event, self.store.json(payload)))
        return event_id

    def system_condition(self,zone,camera,context,at,event='tick'):
        for rule in self.rules.evaluate(event,zone,camera,None,context,at):
            self.violation(rule,dict(zone=zone,camera=camera,captured=set()),context,at)

    def _journey(self, camera, track, at):
        jid = 'J-' + self.store.uid()
        zone = self.cameras[camera]
        simulated = self.cfg['cameras'][camera]['type'] == 'file'
        with self.db.connect() as conn:
            conn.execute('INSERT INTO journeys VALUES (?,?,?,?,?,?,?,?,?,?)',
                         (jid, at.isoformat(), zone, None, None, 'WAITING_FOR_RFID', 'DETECTED', 'TRACKED', 0, simulated))
            self._event(conn, jid, camera, track, at, 'person_detected', {'simulated': simulated})
            candidates = []
            for transition in self.store.configs('zone_transitions'):
                if transition['destination'] != zone:
                    continue
                for p in self.tracks.values():
                    elapsed = (at-p['seen']).total_seconds()
                    if p['zone'] == transition['source'] and p['lost'] and transition.get('minimum', 0) <= elapsed <= transition.get('maximum', 60):
                        candidates.append(dict(journey=p['id'], seconds=elapsed, allowed=transition.get('allowed', True)))
            if candidates:
                self._event(conn, jid, camera, track, at, 'cross_camera_candidates', dict(candidates=candidates, status='Manual evidence review required; time alone does not confirm identity'))
                conn.execute('UPDATE journeys SET review=1 WHERE id=?', (jid,))
        return dict(id=jid, camera=camera, track=str(track), zone=zone, seen=at, arrived=at,
                    scanning=False, approaching=False, restricted=False, verified=False, credential=None,
                    employee=None, card_visible=None, face_visible=None, lost=False, captured=set(), point=None)

    def _capture(self, person, kind, frame, at, visit=None, sample=None):
        if frame is None or not frame.size:
            return
        if self.phase2:
            if len(self.pending_evidence)>=32:
                self.review(person['id'],'evidence_queue_full',at)
                return
            token = self.store.uid()
            with self.db.connect() as conn:
                event_id=self._event(conn,person['id'],person['camera'],person['track'],at,kind+'_evidence_queued',dict(evidence_id=token))
            future = self.evidence.submit(visit or person['id'],kind+'_'+token,frame)
            self.pending_evidence.append((future,dict(id=token,person=person,kind=kind,at=at,visit=visit,sample=sample,event=event_id)))
            person['captured'].add(kind)
            return 'pending'
        try:
            path = self.evidence.save(visit or person['id'], kind + '_' + self.store.uid(), frame)
        except (OSError, ValueError):
            self.review(person['id'], 'evidence_write_failed', at)
            return
        with self.db.connect() as conn:
            conn.execute('INSERT INTO evidence_records VALUES (?,?,?,?,?,?,1)',
                         (self.store.uid(), person['id'], visit, at.isoformat(), kind, str(path)))
        person['captured'].add(kind)
        return str(path)

    def flush_evidence(self, wait=False):
        for future, item in list(self.pending_evidence):
            if not wait and not future.done():
                continue
            self.pending_evidence.remove((future,item))
            try:
                path = future.result()
                with self.db.connect() as conn:
                    conn.execute('INSERT INTO evidence_records VALUES (?,?,?,?,?,?,1)',
                        (item['id'],item['person']['id'],item['visit'],item['at'].isoformat(),item['kind'],str(path)))
                    sample = item['sample']
                    if sample:
                        conn.execute('INSERT INTO evidence_samples VALUES (?,?,?,?,?)',
                            (item['id'],item['person']['camera'],sample['score'],sample['digest'],item['event']))
            except Exception:
                self.review(item['person']['id'],'evidence_write_failed',item['at'])

    def review(self, journey, reason, at):
        with self.db.connect() as conn:
            conn.execute('UPDATE journeys SET review=1 WHERE id=?', (journey,))
            conn.execute("UPDATE visits SET review=1,compliance='REVIEW_REQUIRED' WHERE journey_id=? AND exit IS NULL", (journey,))
            self._event(conn, journey, '', '', at, reason, {})

    def occupancy(self, zone):
        with self.db.connect() as conn:
            value = conn.execute("SELECT COALESCE(SUM(CASE direction WHEN 'ENTRY' THEN 1 WHEN 'EXIT' THEN -1 ELSE 0 END),0) FROM occupancy_events WHERE zone_id=?", (zone,)).fetchone()[0]
            offset = conn.execute('SELECT value FROM application_settings WHERE name=?', ('occupancy.offset.'+zone,)).fetchone()
            return value + (int(offset[0]) if offset else 0)

    def observe(self, batch):
        for camera, obs in batch.items():
            zone = self.cameras.get(camera)
            if zone and self.phase2 and not obs.valid:
                self.system_condition(zone,camera,dict(inference_failure=True),obs.time)
            if not zone or not self.zones[zone]['enabled'] or not obs.valid:
                continue
            self.frames[camera] = (obs.time, obs.frame)
            self.observed_counts[zone] = len(obs.tracks)
            if self.phase2 and self.zones[zone].get('zone_type')=='vault_inside' and zone not in self.startup_checked:
                self.startup_checked.add(zone)
                if obs.tracks and self.occupancy(zone)==0:
                    from services.phase2 import reconcile
                    reconcile(self,zone,len(obs.tracks),'Observed startup baseline; entry times unknown','system',obs.time)
                    with self.db.connect() as conn:
                        conn.execute('INSERT INTO combined_sessions(id,zone_id,start,peak,status) VALUES (?,?,?,?,?)',
                            ('OBS-'+self.store.uid(),zone,obs.time.isoformat(),len(obs.tracks),'OBSERVED_BASELINE'))
                        self._event(conn,None,camera,'',obs.time,'occupied_during_startup',dict(count=len(obs.tracks),entry_time=None))
                    self.system_condition(zone,camera,dict(startup_occupied=True),obs.time)
            clip = self.clips.setdefault(camera, deque(maxlen=20))
            if not clip or (obs.time-clip[-1][0]).total_seconds() >= .2:
                h, w = obs.frame.shape[:2]
                small = cv2.resize(obs.frame, (min(640, w), max(1, int(h*min(640,w)/w))))
                ok, encoded = cv2.imencode('.jpg', small, [cv2.IMWRITE_JPEG_QUALITY, 75])
                if ok: clip.append((obs.time, encoded.tobytes()))
            seen = set()
            for raw, box in obs.tracks.items():
                key = (camera, str(raw))
                point = center(box, obs.frame.shape)
                regions = [r for r in self.regions if r['camera_id'] == camera]
                if any(r['kind'] == 'exclusion' and contains(r['points'], point) for r in regions):
                    continue
                detections = [r for r in regions if r['kind'] == 'detection']
                if detections and not any(contains(r['points'], point) for r in detections):
                    continue
                p = self.tracks.get(key)
                if p is None or p['lost']:
                    p = self._journey(camera, raw, obs.time)
                    self.tracks[key] = p
                    self._capture(p, 'arrival', crop(obs.frame, box), obs.time)
                    self.evaluate('person_detected', p, obs.time, obs.frame)
                seen.add(key)
                p['seen'] = obs.time
                previous = p['point']
                p['point'] = point
                p['scanning'] = any(r['kind'] in ('rfid', 'presentation') and contains(r['points'], point) for r in regions)
                if not regions and 'presentation' in self.cfg['roi'][camera]:
                    p['scanning'] = contains(self.cfg['roi'][camera]['presentation'], point)
                p['card_available'] = obs.card_available
                p['face_available'] = obs.face_available
                p['restricted'] = any(r['kind'] == 'restricted' and contains(r['points'], point) for r in regions)
                approach = any(r['kind'] == 'approach' and contains(r['points'], point) for r in regions)
                directions = [r for r in regions if r['kind'] == 'direction']
                moving = previous is not None and any(
                    (point[0]-previous[0])*(r['points'][1][0]-r['points'][0][0]) +
                    (point[1]-previous[1])*(r['points'][1][1]-r['points'][0][1]) > 0.0001 for r in directions)
                was_approaching = p['approaching']
                p['approaching'] = bool(approach and (moving or was_approaching))
                if p['approaching'] and not was_approaching:
                    with self.db.connect() as conn:
                        self._event(conn, p['id'], camera, raw, obs.time, 'person_approaching', {})
                    self._capture(p, 'approach', crop(obs.frame, box), obs.time)
                    self.evaluate('person_approaching', p, obs.time, obs.frame)
                elif was_approaching and not p['approaching']:
                    with self.db.connect() as conn:
                        active = conn.execute('SELECT 1 FROM visits WHERE journey_id=? AND exit IS NULL',(p['id'],)).fetchone()
                        if not active:
                            self._event(conn,p['id'],camera,raw,obs.time,'approach_cancelled',{})
                for kind, boxes in [('card', obs.cards), ('face', obs.faces)]:
                    # A card/face crop must be contained in exactly one person's box.
                    candidates = [b for b in boxes if box[0] <= b[0] < b[2] <= box[2] and box[1] <= b[1] < b[3] <= box[3]
                                  and sum(other[0] <= b[0] < b[2] <= other[2] and other[1] <= b[1] < b[3] <= other[3] for other in obs.tracks.values()) == 1]
                    if kind == 'face':
                        candidates = [b for b in candidates if not any(max(b[0],card[0]) < min(b[2],card[2]) and max(b[1],card[1]) < min(b[3],card[3]) for card in obs.cards)]
                    p[kind + '_visible'] = bool(candidates) if getattr(obs, kind + '_available', False) else None
                    if candidates and self.phase2:
                        from engines.quality_engine import SampleCollector
                        collector = p.setdefault('samples',{}).setdefault(kind,SampleCollector(self.cfg,kind))
                        sample = collector.observe(obs.time,obs.frame,candidates[0])
                        if sample:
                            self._capture(p,kind,sample['image'],sample['time'],sample=sample)
                            with self.db.connect() as conn:
                                self._event(conn,p['id'],camera,raw,sample['time'],kind+'_captured',dict(sample=len(collector.samples)))
                    elif candidates and kind not in p['captured']:
                        self._capture(p, kind, crop(obs.frame, candidates[0][:4]), obs.time)
                        self.evaluate('id_card_visible' if kind=='card' else 'face_visible', p, obs.time, obs.frame)
                if p['card_visible'] and p['face_visible'] and 'person_with_card' not in p['captured']:
                    self._capture(p, 'person_with_card', crop(obs.frame, box), obs.time)
                self.evaluate('tick', p, obs.time, obs.frame)
            if camera in self.crossings and self.counting.get(camera, True):
                crossing = self.crossings[camera]
                for raw, direction in sorted(crossing.observe(obs.time, obs.tracks, obs.frame.shape), key=lambda v: v[1] != 'ENTRY'):
                    p = self.tracks.get((camera, str(raw)))
                    if p and (camera, str(raw)) in seen:
                        if self.phase2 and self.zones[zone].get('zone_type') == 'branch_entrance':
                            with self.db.connect() as conn:
                                conn.execute('INSERT INTO occupancy_events VALUES (?,NULL,?,?,?,?)',
                                    (self.store.uid(), zone, p['id'], obs.time.isoformat(), direction))
                                self._event(conn, p['id'], camera, raw, obs.time, 'branch_'+direction.lower(), {})
                        elif self.zones[zone].get('vault') or (self.phase2 and self.zones[zone].get('zone_type') == 'vault_entrance'):
                            self.cross(p, direction, obs.time, obs.frame)
                        else:
                            with self.db.connect() as conn:
                                self._event(conn, p['id'], camera, raw, obs.time, 'zone_entry' if direction=='ENTRY' else 'zone_exit', {})
                                conn.execute('UPDATE journeys SET location=? WHERE id=?', ('IN_ZONE' if direction=='ENTRY' else 'BETWEEN_ZONES', p['id']))
                            self._capture(p, 'zone_entry' if direction=='ENTRY' else 'zone_exit', obs.frame, obs.time)
            for key, p in list(self.tracks.items()):
                if key[0] == camera and key not in seen and (obs.time - p['seen']).total_seconds() > self.cfg['system']['track_loss_seconds']:
                    self.lose(p, obs.time)
        if batch:
            self.tick(max(o.time for o in batch.values()))

    def lose(self, p, at):
        if p['lost']:
            return
        p['lost'] = True
        with self.db.connect() as conn:
            conn.execute("UPDATE journeys SET tracking='TRACKING_LOST' WHERE id=?", (p['id'],))
            if self.phase2 and p['approaching']:
                active=conn.execute('SELECT 1 FROM visits WHERE journey_id=? AND exit IS NULL',(p['id'],)).fetchone()
                if not active:
                    self._event(conn,p['id'],p['camera'],p['track'],at,'approach_cancelled',dict(reason='Track lost; entry not confirmed'))
                p['approaching']=False
        self.review(p['id'], 'tracking_lost', at)

    def tick(self, at):
        self.flush_evidence()
        if self.phase2:
            from time import monotonic
            if monotonic()>=self.next_storage_check:
                self.next_storage_check=monotonic()+60
                import shutil
                from services.operational_settings import load
                low=shutil.disk_usage(self.db.directory).free<load(self.db)['storage']['low_space_gib']*1073741824
                for zone in self.zones:self.system_condition(zone,'',dict(low_storage=low),at)
        for p in list(self.tracks.values()):
            if (at - p['seen']).total_seconds() > self.cfg['system']['track_loss_seconds']:
                self.lose(p, at)
            self.evaluate('tick', p, at)
        # Completed/lost transient tracks are bounded; persistent history stays in SQLite.
        with self.db.connect() as conn:
            active_ids={r[0] for r in conn.execute('SELECT journey_id FROM visits WHERE exit IS NULL')}
        self.tracks = {k: p for k, p in self.tracks.items() if p['id'] in active_ids or not p['lost'] or (at-p['seen']).total_seconds() < 300}
        if self.phase2:
            lost_readers=[]
            with self.db.connect() as conn:
                for reader, config in self.readers.items():
                    if not self.reader_online.get(reader):
                        continue
                    for row in conn.execute("SELECT * FROM rfid_presence WHERE reader_id=? AND status='Present'", (reader,)).fetchall():
                        if (at-datetime.fromisoformat(row['last_seen'])).total_seconds() > config.get('presence_timeout',15):
                            conn.execute("UPDATE rfid_presence SET status='Presence lost' WHERE reader_id=? AND uid=?", (reader,row['uid']))
                            self._event(conn, None, '', '', at, 'rfid_presence_lost', dict(reader=reader,uid=row['uid'],reason='Tag no longer observed; movement or RF coverage may explain loss.'))
                            lost_readers.append((reader,config))
            for reader,config in lost_readers:
                self.system_condition(config['zone_id'],reader,dict(presence_lost=True),at)

    def cross(self, p, direction, at, frame=None):
        zone, jid = p['zone'], p['id']
        if self.phase2:
            source = self.zones[zone]
            if source.get('zone_type') != 'vault_entrance':
                return None
            zone = source.get('occupancy_zone', '')
            if zone not in self.zones:
                self.review(jid, 'occupancy_destination_unconfigured', at)
                return None
        with self.db.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            visit = conn.execute('SELECT * FROM visits WHERE journey_id=? AND zone_id=? AND exit IS NULL', (jid, zone)).fetchone()
            if direction == 'ENTRY':
                if visit:
                    return None
                # Authorization is rechecked for the physical destination zone.
                authorized = p['credential'] and self.store.credential(p['credential'], zone, at)[0] == 'Registered and authorized'
                p['verified'] = bool(authorized)
                day = at.strftime('%Y%m%d')
                number = conn.execute('INSERT INTO sequences VALUES (?,1) ON CONFLICT(day) DO UPDATE SET value=value+1 RETURNING value', (day,)).fetchone()[0]
                sid = f"{'VIS' if self.phase2 else 'VLT'}-{day}-{number:06d}"
                conn.execute('INSERT INTO visits VALUES (?,?,?,?,?,NULL,NULL,?,?,?,?,?,0)',
                             (sid, jid, zone, p['camera'], at.isoformat(), 'ACTIVE', 'INCOMPLETE',
                              'VERIFIED_CREDENTIAL' if authorized else 'UNVERIFIED', p['employee'], p['credential']))
                conn.execute("UPDATE journeys SET location='INSIDE_VAULT' WHERE id=?", (jid,))
            else:
                if not visit:
                    completed = conn.execute('SELECT 1 FROM visits WHERE journey_id=? AND zone_id=? AND exit IS NOT NULL', (jid, zone)).fetchone()
                    if completed:
                        return None
                    prior = conn.execute("SELECT 1 FROM tracking_events WHERE journey_id=? AND event='unresolved_exit'", (jid,)).fetchone()
                    if prior:
                        return None
                    self._event(conn, jid, p['camera'], p['track'], at, 'unresolved_exit', {})
                    conn.execute("UPDATE visits SET review=1,compliance='REVIEW_REQUIRED' WHERE zone_id=? AND exit IS NULL", (zone,))
                    count = conn.execute("SELECT COALESCE(SUM(CASE direction WHEN 'ENTRY' THEN 1 WHEN 'EXIT' THEN -1 ELSE 0 END),0) FROM occupancy_events WHERE zone_id=?", (zone,)).fetchone()[0]
                    offset = conn.execute('SELECT value FROM application_settings WHERE name=?',('occupancy.offset.'+zone,)).fetchone()
                    count += int(offset[0]) if offset else 0
                    if count > 0:
                        conn.execute('INSERT INTO occupancy_events VALUES (?,NULL,?,?,?,?)', (self.store.uid(), zone, jid, at.isoformat(), 'EXIT'))
                        if self.phase2:
                            from services.phase2 import combined_cross
                            combined_cross(conn, self.store, zone, direction, at, count-1)
                    return None
                sid = visit['id']
                violations = conn.execute('SELECT 1 FROM violations WHERE journey_id=? AND time>=?', (jid, visit['entry'])).fetchone()
                previous_exit = conn.execute('SELECT MAX(exit) FROM visits WHERE journey_id=? AND exit IS NOT NULL', (jid,)).fetchone()[0]
                kinds = {r[0] for r in conn.execute('SELECT kind FROM evidence_records WHERE journey_id=? AND available=1 AND time>=?', (jid, previous_exit or ''))}
                compliance = 'NON_COMPLIANT' if violations else 'REVIEW_REQUIRED' if visit['review'] else 'INCOMPLETE'
                if not violations and not visit['review'] and {'card', 'face', 'entry'} <= kinds and visit['verification'] == 'VERIFIED_CREDENTIAL' and frame is not None:
                    compliance = 'COMPLIANT'
                conn.execute('UPDATE visits SET exit=?,dwell=?,status=?,compliance=? WHERE id=?',
                             (at.isoformat(), (at-datetime.fromisoformat(visit['entry'])).total_seconds(), 'COMPLETED', compliance, sid))
                conn.execute("UPDATE journeys SET location='EXITED_VAULT' WHERE id=?", (jid,))
            conn.execute('INSERT INTO occupancy_events VALUES (?,?,?,?,?,?)', (self.store.uid(), sid, zone, jid, at.isoformat(), direction))
            if self.phase2:
                from services.phase2 import combined_cross
                count = conn.execute("SELECT COALESCE(SUM(CASE direction WHEN 'ENTRY' THEN 1 ELSE -1 END),0) FROM occupancy_events WHERE zone_id=?", (zone,)).fetchone()[0]
                offset = conn.execute('SELECT value FROM application_settings WHERE name=?', ('occupancy.offset.'+zone,)).fetchone()
                combined_cross(conn, self.store, zone, direction, at, max(0,count+(int(offset[0]) if offset else 0)), sid)
            self._event(conn, jid, p['camera'], p['track'], at, 'person_entered' if direction == 'ENTRY' else 'person_exited', {'visit': sid})
        captured = self._capture(p, 'entry' if direction == 'ENTRY' else 'exit', frame, at, sid)
        if direction == 'EXIT' and not captured:
            with self.db.connect() as conn:
                conn.execute("UPDATE visits SET compliance=CASE WHEN compliance='NON_COMPLIANT' THEN compliance ELSE 'INCOMPLETE' END WHERE id=?", (sid,))
        self.evaluate('person_entered' if direction == 'ENTRY' else 'person_exited', p, at, frame)
        if direction == 'EXIT':
            p.update(verified=False, credential=None, employee=None)
            p['captured'].clear()
        return sid

    def summary(self, at):
        people = []
        with self.db.connect() as conn:
            active = {r['journey_id']:dict(r) for r in conn.execute('SELECT * FROM visits WHERE exit IS NULL')}
            total = conn.execute('SELECT COUNT(*) FROM journeys WHERE substr(created,1,10)=?', (at.date().isoformat(),)).fetchone()[0]
            violations = conn.execute("SELECT COUNT(*) FROM violations WHERE status<>'RESOLVED'").fetchone()[0]
            events = [dict(r) for r in conn.execute('SELECT * FROM tracking_events ORDER BY rowid DESC LIMIT 50')]
        for p in self.tracks.values():
            visit = active.get(p['id'])
            if p['lost'] and not visit: continue
            employee = self.employees.get(p['employee'], {})
            people.append(dict(journey=p['id'], track=p['camera'] + ':' + p['track'], zone=p['zone'],
                               rfid=p.get('credential') or ('Association Unresolved' if p.get('association_uncertain') else 'Not associated'),
                               instruction=('ID Card Model Unavailable' if not p.get('card_available',False) else
                                   'Please show your ID card.' if 'card' not in p['captured'] else
                                   'Please make your face visible.' if 'face' not in p['captured'] else
                                   'RFID not detected.' if not p['credential'] else 'Evidence collection completed.'),
                               employee=employee.get('name', ''), employee_id=p['employee'] or '',
                               designation=employee.get('designation', ''), verification='Credential associated' if p['verified'] else 'Unverified / pending',
                               tracking='Lost — review required' if p['lost'] else 'Tracked',
                               card='Captured' if 'card' in p['captured'] else p['card_visible'], face='Captured' if 'face' in p['captured'] else p['face_visible'], entry=visit['entry'] if visit else '',
                               dwell=round((at-datetime.fromisoformat(visit['entry'])).total_seconds()) if visit else 0,
                               compliance=visit['compliance'] if visit else 'INCOMPLETE'))
        return dict(total=total, occupancy=sum(self.occupancy(z) for z in self.zones if self.zones[z].get('vault')),
                    approaching=sum(p['approaching'] and not p['lost'] for p in self.tracks.values()),
                    verified=sum(p['verified'] and not p['lost'] for p in self.tracks.values()),
                    unverified=sum(not p['verified'] and not p['lost'] for p in self.tracks.values()),
                    violations=violations, people=people, events=events)

    def reader_health(self, reader, online, at):
        config = self.readers.get(reader)
        if not config: return
        self.reader_online[reader] = online
        if self.phase2:
            with self.db.connect() as conn:
                conn.execute('INSERT INTO phase2_health_events VALUES (?,?,?,?,?,?)',
                    (self.store.uid(),reader,'Connected' if online else 'Unavailable',str(online),'RFID reader connectivity',at.isoformat()))
        context = dict(reader_offline=not online)
        for rule in self.rules.evaluate('reader_disconnected', config['zone_id'], reader, None, context, at):
            self.violation(rule, dict(zone=config['zone_id'], camera=reader), context, at)

    def merge_journeys(self, source, destination, reason, actor):
        """Human-reviewed association; source ID is retained, all provenance is logged."""
        if source == destination or not reason.strip() or not actor.strip():
            raise ValueError('Two different journeys, operator and evidence reason are required.')
        at = datetime.now().astimezone()
        with self.db.connect() as conn:
            a = conn.execute('SELECT * FROM journeys WHERE id=?', (source,)).fetchone()
            b = conn.execute('SELECT * FROM journeys WHERE id=?', (destination,)).fetchone()
            if not a or not b: raise ValueError('Journey not found.')
            if a['simulated'] != b['simulated']: raise ValueError('Production and simulated journeys cannot be merged.')
            if a['credential'] and b['credential'] and a['credential'] != b['credential']:
                raise ValueError('Conflicting credentials; correct the association first.')
            conflict = conn.execute('SELECT 1 FROM visits a JOIN visits b ON a.zone_id=b.zone_id WHERE a.journey_id=? AND b.journey_id=? AND a.exit IS NULL AND b.exit IS NULL', (source, destination)).fetchone()
            if conflict: raise ValueError('Both journeys have open visits in the same zone; resolve physical sessions before merging.')
            for table in ('tracking_events', 'credential_associations', 'visits', 'occupancy_events', 'evidence_records', 'violations', 'rule_evaluations'):
                conn.execute(f'UPDATE {table} SET journey_id=? WHERE journey_id=?', (source, destination))
            credential = a['credential'] or b['credential']
            employee = a['employee_id'] or b['employee_id']
            conn.execute("UPDATE journeys SET zone_id=?,location=?,tracking=?,credential=?,employee_id=?,review=1 WHERE id=?",
                         (b['zone_id'], b['location'], b['tracking'], credential, employee, source))
            conn.execute("UPDATE journeys SET location='MERGED',tracking='MERGED',credential=NULL,employee_id=NULL,review=1 WHERE id=?", (destination,))
            self._event(conn, source, '', '', at, 'journeys_merged', dict(source=source, destination=destination, actor=actor, reason=reason))
            conn.execute('INSERT INTO audit_logs(time,action,reference) VALUES (?,?,?)', (at.isoformat(), 'JOURNEYS_MERGED', self.store.json(dict(source=source,destination=destination,actor=actor,reason=reason))))
        for p in self.tracks.values():
            if p['id'] == destination: p.update(id=source, credential=credential, employee=employee, verified=bool(credential))
        allowed = any(t['source']==a['zone_id'] and t['destination']==b['zone_id'] and t.get('allowed')
                      for t in self.store.configs('zone_transitions'))
        if a['zone_id'] != b['zone_id'] and not allowed:
            context = dict(unauthorized_movement=True)
            for rule in self.rules.evaluate('unauthorized_movement', b['zone_id'], '', source, context, at):
                self.violation(rule, dict(id=source, zone=b['zone_id'], camera='', captured=set()), context, at)
        return 'Journeys merged with original camera track events retained; review remains required.'

    def rfid(self, read):
        reader = self.readers.get(read.reader_id)
        if not reader or not reader.get('enabled', True):
            raise ValueError('Reader is not configured or is disabled.')
        zone, at = reader['zone_id'], read.time
        if self.phase2 and read.simulated and not any(c['type']=='file' for c in self.cfg['cameras'].values()):
            raise ValueError('Simulated reads are restricted to isolated development databases.')
        with self.db.connect() as conn:
            conn.execute('INSERT INTO rfid_presence VALUES (?,?,?,?,1,?,?,?) ON CONFLICT(reader_id,uid) DO UPDATE SET '
                'last_seen=MAX(last_seen,excluded.last_seen),read_count=read_count+1,status=excluded.status,antenna=excluded.antenna,strength=excluded.strength',
                (read.reader_id,read.uid,at.isoformat(),at.isoformat(),'Present',read.antenna,read.strength))
        status, employee = self.store.credential(read.uid, zone, at)
        key = (read.reader_id, read.uid)
        last = self.last_reads.get(key)
        duplicate = last and (at-last).total_seconds() < reader.get('duplicate_seconds', 2)
        self.last_reads[key] = at
        self.last_reads = {k: t for k, t in self.last_reads.items() if (at-t).total_seconds() < 3600}
        if duplicate:
            status = 'Duplicate RFID read'
        if read.strength is not None and read.strength < reader.get('strength_threshold', -999):
            status = 'Association pending'
        candidates = [p for p in self.tracks.values() if p['zone'] == zone and p['scanning'] and not p['lost']
                      and 0 <= (at-p['seen']).total_seconds() <= reader.get('association_seconds', 2)
                      and (not reader.get('camera_id') or reader['camera_id'] == p['camera'])]
        with self.db.connect() as conn:
            payload = dict(antenna=read.antenna, strength=read.strength, simulated=read.simulated,
                           authorization=self.store.credential(read.uid, zone, at)[0],
                           employee=employee['employee_id'] if employee else None,
                           employee_name=employee['name'] if employee else None)
            used = conn.execute("SELECT 1 FROM journeys WHERE credential=? AND location<>'EXITED_VAULT'", (read.uid,)).fetchone()
            if status == 'Registered and authorized' and used:
                status = 'Duplicate RFID read' if len(candidates)==1 and candidates[0]['credential']==read.uid else 'Association uncertain'
            if status == 'Registered and authorized':
                if len(candidates) == 1 and not candidates[0]['credential']:
                    p = candidates[0]
                    p.update(credential=read.uid, employee=employee['employee_id'], verified=True)
                    conn.execute("UPDATE journeys SET employee_id=?,credential=?,verification='VERIFIED_CREDENTIAL',simulated=MAX(simulated,?) WHERE id=?",
                                 (p['employee'], read.uid, read.simulated, p['id']))
                    conn.execute('INSERT INTO credential_associations VALUES (?,?,?,?,?,?,?)',
                                 (self.store.uid(), p['id'], read.uid, at.isoformat(), 'SINGLE_SCAN_REGION_CANDIDATE', 'system', 'Unique current candidate; credential holder identity unconfirmed'))
                    self._event(conn, p['id'], p['camera'], p['track'], at, 'rfid_detected', payload)
                else:
                    status = 'Association uncertain' if candidates else 'Association pending'
            if status == 'Association uncertain':
                for p in candidates:
                    p['association_uncertain']=True
                    conn.execute("UPDATE journeys SET verification='ASSOCIATION_UNCERTAIN',review=1,simulated=MAX(simulated,?) WHERE id=?", (read.simulated, p['id']))
            conn.execute('INSERT INTO rfid_reads VALUES (?,?,?,?,?,?)',
                         (self.store.uid(), read.reader_id, read.uid, at.isoformat(), status, self.store.json(payload)))
        for p in candidates:
            if status == 'Registered and authorized':
                self.evaluate('rfid_detected', p, at)
            elif status in ('Unknown RFID', 'Revoked RFID', 'Expired RFID', 'Registered but unauthorized'):
                self.evaluate('rfid_invalid', p, at)
        if self.phase2:
            context=dict(rfid_outside_region=not candidates,
                multiple_cards=len(candidates)==1 and candidates[0]['credential'] not in (None,read.uid),
                credential_reuse=bool(used and status=='Association uncertain'),
                coverage_uncertain=not any(r['kind']=='rfid' and self.cameras.get(r['camera_id'])==zone for r in self.regions))
            self.system_condition(zone,reader.get('camera_id',''),context,at,'rfid_detected')
        return status

    def evaluate(self, event, p, at, frame=None):
        with self.db.connect() as conn:
            visit = conn.execute('SELECT * FROM visits WHERE journey_id=? AND exit IS NULL', (p['id'],)).fetchone()
        context = dict(person_count=sum(not v['lost'] and v['zone']==p['zone'] for v in self.tracks.values()),
                       occupancy=self.occupancy(p['zone']), rfid_valid=p['verified'], unverified=not p['verified'],
                       dwell=(at-datetime.fromisoformat(visit['entry'])).total_seconds() if visit else 0,
                       scanning=p['scanning'] and not p['lost'], approaching=p['approaching'], restricted=p['restricted'] and not p['lost'],
                       card_visible=p['card_visible'], face_visible=p['face_visible'], tracking_lost=p['lost'])
        if self.phase2:
            destination = self.zones[p['zone']].get('occupancy_zone', p['zone'])
            context.update(occupancy=self.occupancy(destination),
                card_available=p.get('card_available',False), face_available=p.get('face_available',False),
                model_unavailable=not p.get('card_available',False),
                association_uncertain=p.get('association_uncertain',False))
            observed = self.observed_counts.get(destination)
            context['occupancy_mismatch'] = observed is not None and observed != context['occupancy']
            context['person_count']=sum(not v['lost'] and v['zone']==p['zone'] and (v['scanning'] or v['approaching']) for v in self.tracks.values())
            from datetime import time,timedelta
            settings=self.zones[p['zone']]
            start=time.fromisoformat(settings.get('operating_start','08:00'))
            end=time.fromisoformat(settings.get('operating_end','20:00'))
            local=at.astimezone().time().replace(tzinfo=None)
            within=start<=local<=end if start<=end else local>=start or local<=end
            context.update(outside_hours=not within,after_closing=not within,
                incomplete_evidence=not ({'face','card'}<=p['captured'] and p['credential']),
                missing_exit=bool(visit and visit['review'] and self.occupancy(destination)==0))
            with self.db.connect() as conn:
                context['repeated_entries']=conn.execute('SELECT COUNT(*) FROM visits WHERE (journey_id=? OR (? IS NOT NULL AND credential=?)) AND entry>=?',
                    (p['id'],p['credential'],p['credential'],(at-timedelta(seconds=settings.get('reentry_window',1800))).isoformat())).fetchone()[0]
        from datetime import timedelta
        window = self.zones[p['zone']].get('credential_window', 15)
        with self.db.connect() as conn:
            reads = conn.execute('SELECT uid,reader_id,payload FROM rfid_reads WHERE time>=? AND time<=?', ((at-timedelta(seconds=window)).isoformat(), at.isoformat())).fetchall()
        credentials = {r['uid'] for r in reads if self.readers.get(r['reader_id'], {}).get('zone_id') == p['zone']
                       and json.loads(r['payload']).get('authorization') == 'Registered and authorized'}
        context['credential_shortage'] = max(0, context['person_count'] - len(credentials))
        context['extra_credentials'] = max(0, len(credentials)-context['person_count'])
        for rule in self.rules.evaluate(event, p['zone'], p['camera'], p['id'], context, at):
            self.violation(rule, p, context, at, visit['id'] if visit else None, frame)

    def snapshot(self, at):
        """Compatibility view for the existing dashboard; no second occupancy engine."""
        with self.db.connect() as conn:
            row = conn.execute('SELECT * FROM combined_sessions ORDER BY rowid DESC LIMIT 1').fetchone()
            baselines = {r['zone_id']: r['known'] for r in conn.execute('SELECT * FROM occupancy_baselines')}
            events = [dict(r) for r in conn.execute('SELECT * FROM tracking_events ORDER BY rowid DESC LIMIT 50')]
            evidence={r['journey_id']:r['path'] for r in reversed(conn.execute('SELECT journey_id,path FROM evidence_records WHERE available=1 ORDER BY rowid DESC LIMIT 200').fetchall())}
        vault_zones = [z for z,v in self.zones.items() if v.get('zone_type')=='vault_inside']
        branch_zones = [z for z,v in self.zones.items() if v.get('zone_type')=='branch_entrance']
        inside = sum(self.occupancy(z) for z in vault_zones)
        branch = sum(self.occupancy(z) for z in branch_zones)
        known = bool(branch_zones) and all(baselines.get(z) for z in branch_zones)
        outside = max(0,branch-inside) if known else None
        s = dict(row) if row else {}
        timeline=[dict(id=e['id'],time=e['time'],name=e['event'].replace('_',' ').title(),status='DONE',person=e['journey_id'] or '',evidence=evidence.get(e['journey_id'],''),remarks='') for e in reversed(events)]
        elapsed = 0
        if s:
            elapsed = max(0, ((datetime.fromisoformat(s['end']) if s.get('end') else at)-datetime.fromisoformat(s['start'])).total_seconds())
            s['persons'] = []
            s['events'] = timeline
        instruction = 'ONE PERSON INSIDE' if inside==1 else 'Monitoring active'
        if any(not p.get('card_available',False) for p in self.tracks.values() if not p['lost']):
            instruction += ' | ID Card Model Unavailable'
        if known and branch<inside:
            instruction += ' | Branch/vault count discrepancy: reconcile occupancy'
        return dict(session=s or None, duration=elapsed, occupied=elapsed, stays={},
            visible=sum(p['approaching'] and not p['lost'] for p in self.tracks.values()),
            vault_visible=sum(self.observed_counts.get(z,0) for z in vault_zones),
            instruction=instruction,workflow='PHASE 2',live_inside=max(0,inside),live_outside=outside,
            outside_estimated=not known,phase2=True,events=timeline)

    def manual_association(self, journey, uid, reason, actor):
        if not reason.strip() or not actor.strip():
            raise ValueError('Audited operator and reason are required.')
        at = datetime.now().astimezone()
        with self.db.connect() as conn:
            row = conn.execute('SELECT * FROM journeys WHERE id=?', (journey,)).fetchone()
            if not row: raise ValueError('Journey not found.')
            status, employee = self.store.credential(uid, row['zone_id'], at)
            if status != 'Registered and authorized': raise ValueError(status)
            used = conn.execute("SELECT id FROM journeys WHERE credential=? AND id<>? AND location<>'EXITED_VAULT'", (uid, journey)).fetchone()
            if used: raise ValueError('Credential already associated with another active journey.')
            conn.execute("UPDATE journeys SET credential=?,employee_id=?,verification='MANUALLY_ASSOCIATED',review=1 WHERE id=?", (uid, employee['employee_id'], journey))
            conn.execute('INSERT INTO credential_associations VALUES (?,?,?,?,?,?,?)',
                         (self.store.uid(), journey, uid, at.isoformat(), 'MANUAL', actor, reason))
            self._event(conn, journey, '', '', at, 'manual_association', dict(actor=actor, reason=reason, previous_credential=row['credential'], credential=uid))
            conn.execute('INSERT INTO audit_logs(time,action,reference) VALUES (?,?,?)',
                         (at.isoformat(), 'ASSOCIATION_CORRECTED', self.store.json(dict(journey=journey, actor=actor, reason=reason))))
        for p in self.tracks.values():
            if p['id'] == journey: p.update(credential=uid, employee=employee['employee_id'], verified=True)
        return 'Association corrected; historical entry verification is preserved for audit.'

    def resolve_exit(self, visit_id, event_id, reason, actor):
        if not reason.strip() or not actor.strip():
            raise ValueError('Operator and evidence reason are required.')
        with self.db.connect() as conn:
            visit = conn.execute('SELECT * FROM visits WHERE id=? AND exit IS NULL', (visit_id,)).fetchone()
            event = conn.execute("SELECT * FROM tracking_events WHERE id=? AND event='unresolved_exit'", (event_id,)).fetchone()
            if not visit or not event:
                raise ValueError('An open visit and observed unresolved exit event are required.')
            exit_event = conn.execute("SELECT * FROM occupancy_events WHERE journey_id=? AND time=? AND zone_id=? AND direction='EXIT' AND visit_id IS NULL",
                                      (event['journey_id'], event['time'], visit['zone_id'])).fetchone()
            if not exit_event or event['time'] < visit['entry']:
                raise ValueError('Exit is already resolved, precedes entry, or belongs to a different zone.')
            dwell = (datetime.fromisoformat(event['time'])-datetime.fromisoformat(visit['entry'])).total_seconds()
            conn.execute("UPDATE visits SET exit=?,dwell=?,status='COMPLETED',review=1,compliance=CASE WHEN compliance='NON_COMPLIANT' THEN compliance ELSE 'REVIEW_REQUIRED' END WHERE id=?",
                         (event['time'], dwell, visit_id))
            conn.execute('UPDATE occupancy_events SET visit_id=? WHERE id=?', (visit_id, exit_event['id']))
            self._event(conn, visit['journey_id'], event['camera_id'], event['local_id'], datetime.now().astimezone(), 'exit_association_corrected',
                        dict(observed_exit_event=event_id, observed_exit_time=event['time'], actor=actor, reason=reason))
            conn.execute('INSERT INTO audit_logs(time,action,reference) VALUES (?,?,?)',
                         (datetime.now().astimezone().isoformat(), 'EXIT_ASSOCIATION_CORRECTED', self.store.json(dict(visit=visit_id,event=event_id,actor=actor,reason=reason))))
        return 'Exit linked to the observed timestamp; occupancy was not changed again.'

    def violation(self, rule, p, context, at, visit=None, frame=None):
        if frame is None:
            latest = self.frames.get(p['camera'])
            if latest and 0 <= (at-latest[0]).total_seconds() <= 2:
                frame = latest[1]
        self.action_event(dict(name=rule['name'], severity=rule['severity'], actions=rule['actions'], journey=p.get('id')))
        if self.phase2 and 'video' in rule['actions']:
            from datetime import timedelta
            self.record_until=at+timedelta(seconds=10)
        if any(action in rule['actions'] for action in ('violation', 'warning', 'critical')):
            with self.db.connect() as conn:
                conn.execute('INSERT INTO violations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                             (self.store.uid(), at.isoformat(), p['zone'], p['camera'], p.get('id'), visit,
                              rule['id'], rule['version'], rule['severity'], self.store.json(rule['conditions']),
                              self.store.json(context), 'OPEN', ''))
                if visit:
                    conn.execute("UPDATE visits SET compliance='NON_COMPLIANT' WHERE id=?", (visit,))
        if p.get('id') and 'review' in rule['actions']:
            self.review(p['id'], 'rule_manual_review', at)
        if p.get('id') and (rule.get('evidence') or 'snapshot' in rule['actions']):
            self._capture(p, 'violation', frame, at, visit)
        if not self.phase2 and p.get('id') and 'video' in rule['actions']:
            samples = [s for s in self.clips.get(p['camera'], []) if 0 <= (at-s[0]).total_seconds() <= 4]
            try:
                path = self.evidence.save_video(visit or p['id'], 'violation_' + self.store.uid(), samples)
                with self.db.connect() as conn:
                    conn.execute('INSERT INTO evidence_records VALUES (?,?,?,?,?,?,1)',
                                 (self.store.uid(), p['id'], visit, at.isoformat(), 'video', path))
            except (ValueError, OSError):
                self.review(p['id'], 'video_evidence_unavailable', at)

    def health(self, camera, status, at):
        if self.statuses.get(camera) == status:
            return
        self.statuses[camera] = status
        if self.phase2:
            with self.db.connect() as conn:
                conn.execute('INSERT INTO phase2_health_events VALUES (?,?,?,?,?,?)',
                    (self.store.uid(),camera,status,status,'Camera worker state changed',at.isoformat()))
        zone = self.cameras.get(camera)
        if not zone:
            return
        offline = status not in ('Live', 'Disabled')
        if self.phase2 and status!='Live' and self.zones[zone].get('zone_type')=='branch_entrance':
            with self.db.connect() as conn:
                conn.execute('UPDATE occupancy_baselines SET known=0 WHERE zone_id=?',(zone,))
        if offline:
            self.frames.pop(camera, None)
            self.clips.pop(camera, None)
            for p in self.tracks.values():
                if p['camera'] == camera:
                    self.lose(p, at)
            if camera in self.crossings:
                self.crossings[camera].reset()
        context = dict(camera_offline=offline,camera_frozen=status=='Frozen')
        for rule in self.rules.evaluate('camera_disconnected', zone, camera, None, context, at):
            self.violation(rule, dict(zone=zone, camera=camera), context, at)
