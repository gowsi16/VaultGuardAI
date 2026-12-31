"""Individual journeys and physical crossing ledger, owned by the session worker."""
from datetime import datetime, timedelta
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
from core.live_counts import category, aggregate
from core.monitoring_modes import UNIFIED, CAMERA, RFID, uses_rfid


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
        self.monitoring_session_id=None
        self.monitoring_mode = UNIFIED
        self.monitoring_start=None
        self.monitoring_stopped=False
        self.session_entries=0
        self.session_exits=0
        self.session_violations=0
        self.session_events=[]
        self.session_evidence=[]
        self.camera_obs={}
        self.authoritative_crossing_camera = None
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
            self.rules.configured = [r for r in self.rules.configured
                                     if (r['id'].startswith('phase2-') or r.get('primary'))
                                     and r.get('availability') == 'Available']
        self.zones = {v['id']: v for v in self.store.configs('zones')}
        camera_configs = self.store.configs('configured_cameras')
        self.cameras = {v['id']: v['zone_id'] for v in camera_configs
                        if v.get('zone_id') and v.get('enabled', True)
                        and self.cfg.get('cameras', {}).get(v['id'], {}).get('type') != 'disabled'}
        self.counting = {v['id']: v.get('counts_crossings', True) for v in camera_configs}
        self.regions = self.store.configs('detection_regions')
        self.readers = {v['id']: v for v in self.store.configs('rfid_readers')}
        self.employees = {v['id']: v for v in self.store.configs('employees')}
        doorway_candidates = [c for c, z in self.cameras.items()
                              if self.zones.get(z, {}).get('zone_type') == 'vault_entrance']
        if not doorway_candidates:
            doorway_candidates = [c for c, z in self.cameras.items()
                                  if self.zones.get(z, {}).get('zone_type') == 'vault_inside']
        self.authoritative_crossing_camera = doorway_candidates[0] if doorway_candidates else None
        for camera, zone in self.cameras.items():
            if camera not in self.cfg['roi']:
                continue
            roi = deepcopy(self.cfg['roi'][camera])
            for region in self.regions:
                if region['camera_id'] == camera and region['kind'] in ('outside', 'inside', 'transition', 'line'):
                    roi[region['kind']] = region['points']
            lines = [r for r in self.regions if r['camera_id'] == camera and r['kind'] in ('entry_line', 'exit_line')]
            for kind in ('entry_line', 'exit_line'):
                pts = self.cfg['roi'].get(camera, {}).get(kind)
                if pts and len(pts) == 2 and not any(r['kind'] == kind for r in lines):
                    lines.append(dict(id=f'{camera}-{kind}', camera_id=camera, kind=kind, points=pts))
            signature = self.store.json(dict(roi=roi, lines=lines, vault=self.zones.get(zone, {}).get('vault')))
            if self.crossing_config.get(camera) == signature:
                continue
            self.crossing_config[camera] = signature
            self.crossings.pop(camera, None)
            role = self.zones.get(zone, {}).get('zone_type')
            can_count = (role == 'branch_entrance' or camera == self.authoritative_crossing_camera) if self.phase2 else self.zones.get(zone, {}).get('vault')
            if lines and (can_count or not self.phase2):
                self.crossings[camera] = DirectionalLines(lines, self.cfg['system']['track_loss_seconds'],
                    self.cfg['system']['hysteresis'], self.cfg['system']['crossing_frames'],
                    reverse=bool(roi.get('reverse', False)))
            elif 'line' in roi and 'outside' in roi and 'inside' in roi and can_count:
                config = deepcopy(self.cfg)
                config['roi']['vault'] = roi
                self.crossings[camera] = CrossingEngine(config)

    def _roi_polygon(self, camera, kind):
        region = next((r['points'] for r in self.regions if r['camera_id'] == camera and r['kind'] == kind), None)
        if region and len(region) >= 3:
            return region
        pts = self.cfg['roi'].get(camera, {}).get(kind)
        return pts if pts and len(pts) >= 3 else None

    def _is_excluded(self, camera, point):
        for r in self.regions:
            if r['camera_id'] == camera and r['kind'] in ('exclusion', 'ignored') and len(r['points']) >= 3 and contains(r['points'], point):
                return True
        return any(len(poly) >= 3 and contains(poly, point) for poly in self.cfg['roi'].get(camera, {}).get('ignored', []))

    def _pick_source(self, explicit_cams, fallback_cams):
        candidates = [c for c in (explicit_cams or fallback_cams)
                      if self.cfg['cameras'].get(c, {}).get('type') != 'disabled']
        if not candidates:
            candidates = explicit_cams or fallback_cams
        return candidates[:1] if candidates else []

    def _outside_sources(self):
        explicit = [c for c in self.cameras if self._roi_polygon(c, 'outside') is not None]
        explicit.sort(key=lambda c: {'vault_entrance': 0, 'vault_inside': 1}.get(self.zones.get(self.cameras[c], {}).get('zone_type'), 2))
        fallback = [c for c, z in self.cameras.items() if self.zones.get(z, {}).get('zone_type') == 'vault_entrance']
        if not fallback and 'entrance' in self.cameras:
            fallback = ['entrance']
        return self._pick_source(explicit, fallback)

    def _inside_sources(self):
        explicit = [c for c in self.cameras if self._roi_polygon(c, 'inside') is not None]
        explicit.sort(key=lambda c: 0 if self.zones.get(self.cameras[c], {}).get('zone_type') == 'vault_inside' else 1)
        fallback = [c for c, z in self.cameras.items() if self.zones.get(z, {}).get('zone_type') == 'vault_inside']
        if not fallback and 'vault' in self.cameras:
            fallback = ['vault']
        return self._pick_source(explicit, fallback)

    def start_monitoring_session(self, at=None, mode=UNIFIED):
        at = (at or datetime.now().astimezone()).astimezone()
        if self.monitoring_session_id:
            return self.monitoring_session_id
        self.monitoring_mode = mode
        self.monitoring_stopped = False
        self.session_entries = 0
        self.session_exits = 0
        self.session_violations = 0
        self.session_events = []
        self.session_evidence = []
        self.tracks.clear()
        # Live observations belong to cameras, not to the event session.
        self.startup_checked.clear()
        for crossing in self.crossings.values():
            crossing.reset()
        vault_zones = [z for z, v in self.zones.items() if v.get('zone_type') == 'vault_inside' or v.get('vault')]
        inside = max(0, sum(self.occupancy(z) for z in vault_zones))
        sid = self.db.next_monitoring_id(at)
        self.db.start_monitoring_session(sid, at, inside if mode != RFID else 0, mode)
        self.monitoring_session_id = sid
        self.monitoring_start = at
        with self.db.connect() as conn:
            self._event(conn, None, '', '', at, 'monitoring_started', dict(session_id=sid, preserved_occupancy=inside))
        return sid

    def stop_monitoring_session(self, at=None):
        at = (at or datetime.now().astimezone()).astimezone()
        self.flush_evidence(wait=True)
        sid = self.monitoring_session_id
        if not sid:
            return None
        vault_zones = [z for z, v in self.zones.items() if v.get('zone_type') == 'vault_inside' or v.get('vault')]
        inside = max(0, sum(self.occupancy(z) for z in vault_zones))
        status = 'INTERRUPTED' if inside > 0 and self.monitoring_mode != RFID else 'COMPLETED'
        with self.db.connect() as conn:
            self._event(conn, None, '', '', at, 'monitoring_stopped', dict(session_id=sid, occupancy=inside))
            if self.monitoring_mode != RFID:
                conn.execute("UPDATE combined_sessions SET status='INTERRUPTED' WHERE end IS NULL")
                conn.execute('UPDATE occupancy_baselines SET known=0')
        self.db.end_monitoring_session(sid, at, status)
        self.monitoring_session_id = None
        self.monitoring_start = None
        self.monitoring_stopped = True
        self.tracks.clear()
        self.camera_obs.clear()
        return sid

    def _event(self, conn, journey, camera, track, at, event, payload):
        event_id=self.store.uid()
        conn.execute('INSERT INTO tracking_events VALUES (?,?,?,?,?,?,?)',
                     (event_id, journey, camera, str(track), at.isoformat(), event, self.store.json(payload)))
        if self.monitoring_session_id:
            conn.execute('INSERT OR IGNORE INTO monitoring_session_links VALUES (?,?,?)',
                         (self.monitoring_session_id, 'event', event_id))
            self.session_events.append(dict(id=event_id, journey_id=journey, camera_id=camera,
                                            local_id=str(track), time=at.isoformat(), event=event,
                                            payload=self.store.json(payload)))
        return event_id

    def system_condition(self,zone,camera,context,at,event='tick'):
        for rule in self.rules.evaluate(event,zone,camera,None,context,at):
            if not self._rule_active(rule): continue
            self.violation(rule,dict(zone=zone,camera=camera,captured=set()),context,at)

    def _rule_active(self, rule):
        if not self.monitoring_session_id:
            return True
        rfid_fields = {'rfid_valid', 'unverified', 'credential_shortage', 'extra_credentials',
                       'association_uncertain', 'presence_lost', 'rfid_outside_region',
                       'multiple_cards', 'credential_reuse', 'coverage_uncertain', 'reader_offline',
                       'incomplete_evidence'}
        dependent = rule.get('trigger') in ('rfid_detected', 'rfid_missing', 'rfid_invalid', 'reader_disconnected') or any(
            condition.get('field') in rfid_fields for condition in rule.get('conditions', []))
        if self.monitoring_mode == CAMERA:
            return not dependent
        if self.monitoring_mode == UNIFIED and dependent and rule.get('trigger') != 'reader_disconnected':
            zone = rule.get('zone_id')
            relevant = [r for r in self.readers.values() if r.get('enabled', True) and
                        (r.get('zone_id') == zone or any(a.get('zone_id') == zone for a in r.get('antennas', [])))]
            return any(self.reader_online.get(r['id'], False) for r in relevant)
        return True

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
            eid = self.store.uid()
            conn.execute('INSERT INTO evidence_records VALUES (?,?,?,?,?,?,1)',
                         (eid, person['id'], visit, at.isoformat(), kind, str(path)))
            if self.monitoring_session_id:
                conn.execute('INSERT OR IGNORE INTO monitoring_session_links VALUES (?,?,?)',
                             (self.monitoring_session_id, 'evidence', eid))
                self.session_evidence.append(dict(id=eid, journey_id=person['id'], visit_id=visit,
                                                  time=at.isoformat(), kind=kind, path=str(path),
                                                  camera_id=person.get('camera', '')))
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
                    if self.monitoring_session_id:
                        conn.execute('INSERT OR IGNORE INTO monitoring_session_links VALUES (?,?,?)',
                                     (self.monitoring_session_id, 'evidence', item['id']))
                        self.session_evidence.append(dict(id=item['id'], journey_id=item['person']['id'], visit_id=item['visit'],
                                                          time=item['at'].isoformat(), kind=item['kind'], path=str(path),
                                                          camera_id=item['person'].get('camera', '')))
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
            if not obs.valid:
                self.camera_obs[camera] = dict(valid=False, time=obs.time, outside_tracks=set(), inside_tracks=set())
            if zone and self.phase2 and not obs.valid:
                self.system_condition(zone,camera,dict(inference_failure=True),obs.time)
            if not zone or not self.zones[zone]['enabled'] or not obs.valid:
                continue
            self.frames[camera] = (obs.time, obs.frame)
            outside_poly = self._roi_polygon(camera, 'outside')
            if outside_poly is None and self.zones[zone].get('zone_type') == 'vault_entrance':
                outside_poly = self._roi_polygon(camera, 'entrance') or self._roi_polygon(camera, 'detection')
            if outside_poly is None and self.zones[zone].get('zone_type') == 'branch_entrance':
                outside_poly = self._roi_polygon(camera, 'detection') or self._roi_polygon(camera, 'entrance')
            inside_poly = self._roi_polygon(camera, 'inside')
            outside_tracks = set()
            inside_tracks = set()
            for raw, box in obs.tracks.items():
                pt = center(box, obs.frame.shape)
                if self._is_excluded(camera, pt):
                    continue
                in_inside = inside_poly is not None and contains(inside_poly, pt)
                if in_inside:
                    inside_tracks.add(str(raw))
                elif self.zones[zone].get('zone_type') == 'vault_inside' and inside_poly is None and outside_poly is None:
                    inside_tracks.add(str(raw))
                elif self.zones[zone].get('zone_type') != 'vault_inside' and outside_poly is None and inside_poly is None:
                    outside_tracks.add(str(raw))
                branch_area = self.zones[zone].get('zone_type') == 'branch_entrance'
                if ((outside_poly is not None and contains(outside_poly, pt) and (branch_area or not in_inside))
                        or (branch_area and in_inside)):
                    outside_tracks.add(str(raw))
            self.camera_obs[camera] = dict(valid=True, time=obs.time, outside_tracks=outside_tracks, inside_tracks=inside_tracks)
            self.observed_counts[zone] = len(inside_tracks) if self.zones[zone].get('zone_type') == 'vault_inside' else len(obs.tracks)
            if self.phase2 and self.zones[zone].get('zone_type')=='vault_inside' and zone not in self.startup_checked:
                self.startup_checked.add(zone)
                if inside_tracks and self.occupancy(zone)==0:
                    from services.phase2 import reconcile
                    reconcile(self,zone,len(inside_tracks),'Observed startup baseline; entry times unknown','system',obs.time)
                    with self.db.connect() as conn:
                        conn.execute('INSERT INTO combined_sessions(id,zone_id,start,peak,status) VALUES (?,?,?,?,?)',
                            ('OBS-'+self.store.uid(),zone,obs.time.isoformat(),len(inside_tracks),'OBSERVED_BASELINE'))
                        self._event(conn,None,camera,'',obs.time,'occupied_during_startup',dict(count=len(inside_tracks),entry_time=None))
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
                        detail = next((item for item in obs.candidates if item['box'] == candidates[0]), None) if kind == 'card' else None
                        evidence_kind = ('card' if detail and detail.get('reference') else 'card_candidate') if detail else kind
                        collector = p.setdefault('samples',{}).setdefault(evidence_kind,SampleCollector(self.cfg,kind))
                        if kind == 'card' and not self.cfg['models']['id_card']['enabled']:
                            collector.quality.model = {**collector.quality.model, 'enabled': True}
                        if kind == 'card':
                            collector.quality.system = {**collector.quality.system,
                                'stable_seconds': self.cfg.get('card_capture', {}).get('stability_seconds', .4)}
                        sample = collector.observe(obs.time,obs.frame,candidates[0])
                        if sample:
                            if detail:
                                sample['image'] = detail['image']
                            self._capture(p,evidence_kind,sample['image'],sample['time'],sample=sample)
                            if kind == 'card' and 'person_with_card' not in p['captured']:
                                self._capture(p, 'person_with_card', crop(obs.frame, box), obs.time)
                            with self.db.connect() as conn:
                                self._event(conn,p['id'],camera,raw,sample['time'],evidence_kind+'_captured',
                                            dict(sample=len(collector.samples),status=detail['status'] if detail else 'Captured'))
                    elif candidates and kind not in p['captured']:
                        self._capture(p, kind, crop(obs.frame, candidates[0][:4]), obs.time)
                        self.evaluate('id_card_visible' if kind=='card' else 'face_visible', p, obs.time, obs.frame)
                if p['card_visible'] and p['face_visible'] and 'person_with_card' not in p['captured']:
                    self._capture(p, 'person_with_card', crop(obs.frame, box), obs.time)
                self.evaluate('person_detected', p, obs.time, obs.frame)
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
            if (self.phase2 and self.monitoring_mode != CAMERA and p.get('scanning') and not p.get('credential') and not p.get('lost')
                    and not p.get('missing_rfid_reported') and (at-p['arrived']).total_seconds() >= 5):
                healthy = any(r.get('enabled', True) and self.reader_online.get(r['id'], False)
                              for r in self.readers.values() if r['zone_id'] == p['zone'] or
                              any(a.get('zone_id') == p['zone'] for a in r.get('antennas', [])))
                if healthy:
                    cutoff=(at-timedelta(seconds=5)).isoformat()
                    with self.db.connect() as conn:
                        observed=conn.execute("SELECT 1 FROM rfid_reads WHERE time>=? AND json_extract(payload,'$.zone')=? LIMIT 1",
                                              (cutoff,p['zone'])).fetchone()
                        if not observed:
                            self._event(conn,p['id'],p['camera'],p['track'],at,'rfid_evidence_missing',
                                        dict(zone=p['zone'],note='No RFID observation; association remains uncertain'))
                    if not observed:
                        self.evaluate('rfid_missing', p, at)
                    p['missing_rfid_reported']=True
            self.evaluate('tick', p, at)
        # Completed/lost transient tracks are bounded; persistent history stays in SQLite.
        with self.db.connect() as conn:
            active_ids={r[0] for r in conn.execute('SELECT journey_id FROM visits WHERE exit IS NULL')}
        self.tracks = {k: p for k, p in self.tracks.items() if p['id'] in active_ids or not p['lost'] or (at-p['seen']).total_seconds() < 300}
        if self.phase2 and self.monitoring_mode != CAMERA:
            lost_readers=[]
            with self.db.connect() as conn:
                for reader, config in self.readers.items():
                    if not self.reader_online.get(reader):
                        continue
                    for row in conn.execute("SELECT * FROM rfid_presence WHERE reader_id=? AND status IN ('Present','Uncertain')", (reader,)).fetchall():
                        antenna_cfg = next((a for a in config.get('antennas', []) if str(a.get('port')) == str(row['antenna'])), {})
                        timeout = antenna_cfg.get('presence_timeout', config.get('presence_timeout',15))
                        if (at-datetime.fromisoformat(row['last_seen'])).total_seconds() > timeout:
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
                inside_after = max(0,count+(int(offset[0]) if offset else 0))
                combined_cross(conn, self.store, zone, direction, at, inside_after, sid)
            else:
                inside_after = 0
            if self.monitoring_session_id:
                conn.execute('INSERT OR IGNORE INTO monitoring_session_links VALUES (?,?,?)',
                             (self.monitoring_session_id, 'visit', sid))
                if direction == 'ENTRY':
                    self.session_entries += 1
                else:
                    self.session_exits += 1
            self._event(conn, jid, p['camera'], p['track'], at, 'person_entered' if direction == 'ENTRY' else 'person_exited', {'visit': sid})
        if self.monitoring_session_id:
            self.db.update_monitoring_session(
                self.monitoring_session_id,
                entries=self.session_entries,
                exits=self.session_exits,
                peak=inside_after,
            )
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

    def reader_health(self, reader, online, at, session_owned=True):
        config = self.readers.get(reader)
        if not config: return
        self.reader_online[reader] = online
        if not online:
            with self.db.connect() as conn:
                conn.execute("UPDATE rfid_presence SET status='Uncertain' WHERE reader_id=? AND status='Present'", (reader,))
                if session_owned:
                    self._event(conn, None, '', '', at, 'rfid_reader_disconnected', dict(reader=reader, coverage='uncertain'))
        if not session_owned:
            return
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

    def rfid(self, read, session_owned=True):
        reader = self.readers.get(read.reader_id)
        if not reader or not reader.get('enabled', True):
            raise ValueError('Reader is not configured or is disabled.')
        antenna = next((a for a in reader.get('antennas', []) if str(a.get('port')) == read.antenna), {})
        zone, at = antenna.get('zone_id') or reader['zone_id'], read.time
        if not session_owned:
            with self.db.connect() as conn:
                conn.execute('INSERT INTO rfid_presence VALUES (?,?,?,?,1,?,?,?) ON CONFLICT(reader_id,uid) DO UPDATE SET '
                    'last_seen=MAX(last_seen,excluded.last_seen),read_count=read_count+1,status=excluded.status,antenna=excluded.antenna,strength=excluded.strength',
                    (read.reader_id,read.uid,at.isoformat(),at.isoformat(),'Present',read.antenna,read.strength))
                conn.execute('INSERT INTO rfid_reads VALUES (?,?,?,?,?,?)',
                             (self.store.uid(),read.reader_id,read.uid,at.isoformat(),'Standalone observed',
                              self.store.json(dict(tid=read.tid,antenna=read.antenna,zone=zone,
                                                   strength=read.strength,session_id=None))))
            return 'Standalone observed'
        if reader.get('type') in ('cf81x', 'sdk'):
            # The vendor sample inventories TID. A sighting is evidence, never identity or occupancy.
            newly_seen = False
            with self.db.connect() as conn:
                previous = conn.execute('SELECT status FROM rfid_presence WHERE reader_id=? AND uid=?',
                                        (read.reader_id, read.uid)).fetchone()
                conn.execute('INSERT INTO rfid_presence VALUES (?,?,?,?,1,?,?,?) ON CONFLICT(reader_id,uid) DO UPDATE SET '
                    'last_seen=MAX(last_seen,excluded.last_seen),read_count=read_count+1,status=excluded.status,antenna=excluded.antenna,strength=excluded.strength',
                    (read.reader_id,read.uid,at.isoformat(),at.isoformat(),'Present',read.antenna,read.strength))
                payload = dict(tid=read.tid, epc='', antenna=read.antenna, zone=zone, strength=read.strength,
                               session_id=self.monitoring_session_id, association='Uncertain')
                read_id = self.store.uid()
                conn.execute('INSERT INTO rfid_reads VALUES (?,?,?,?,?,?)',
                             (read_id,read.reader_id,read.uid,at.isoformat(),'Observed',self.store.json(payload)))
                if self.monitoring_session_id:
                    conn.execute('INSERT OR IGNORE INTO monitoring_session_links VALUES (?,?,?)',
                                 (self.monitoring_session_id, 'rfid', read_id))
                if not previous or previous['status'] != 'Present':
                    newly_seen = True
                    self._event(conn,None,'','',at,'rfid_tag_detected',dict(reader=read.reader_id,uid=read.uid,zone=zone,antenna=read.antenna))
            if newly_seen and self.zones.get(zone, {}).get('zone_type') == 'vault_inside':
                camera_count = sum(p['zone'] == zone and not p['lost'] for p in self.tracks.values())
                cutoff = (at-timedelta(seconds=float(antenna.get('presence_timeout',reader.get('presence_timeout',15))))).isoformat()
                with self.db.connect() as conn:
                    tag_count = conn.execute("SELECT COUNT(DISTINCT uid) FROM rfid_reads WHERE time>=? AND status='Observed' AND json_extract(payload,'$.zone')=?",
                                             (cutoff,zone)).fetchone()[0]
                    if tag_count != camera_count:
                        self._event(conn,None,'','',at,'rfid_possible_count_mismatch',
                                    dict(zone=zone,tags=tag_count,camera_persons=camera_count,
                                         note='Possible evidence mismatch; RF overlap and missed reads require review'))
            return 'Observed'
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
                           session_id=self.monitoring_session_id,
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
            read_id = self.store.uid()
            conn.execute('INSERT INTO rfid_reads VALUES (?,?,?,?,?,?)',
                         (read_id, read.reader_id, read.uid, at.isoformat(), status, self.store.json(payload)))
            if self.monitoring_session_id:
                conn.execute('INSERT OR IGNORE INTO monitoring_session_links VALUES (?,?,?)',
                             (self.monitoring_session_id, 'rfid', read_id))
        for p in candidates:
            if status == 'Registered and authorized':
                self.evaluate('rfid_detected', p, at)
            elif status in ('Unknown RFID', 'Revoked RFID', 'Expired RFID', 'Registered but unauthorized'):
                self.evaluate('rfid_invalid', p, at)
        if self.phase2 and self.monitoring_mode != RFID:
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
            if not self._rule_active(rule): continue
            self.violation(rule, p, context, at, visit['id'] if visit else None, frame)

    def _zone_obs_status(self, cam_ids, track_key, at):
        if not cam_ids:
            return 'Unavailable', None
        if self.monitoring_stopped:
            return 'Stopped', None
        cam = cam_ids[0]
        cam_state = self.statuses.get(cam)
        if cam_state in ('Offline', 'Disconnected', 'Disabled', 'Ended', 'Frozen'):
            return 'Unavailable', None
        obs = self.camera_obs.get(cam)
        if obs is None:
            return 'Connecting', None
        if not obs['valid']:
            return 'Unavailable', None
        stale_limit = max(5.0, float(self.cfg['system'].get('track_loss_seconds', 2.0)) * 3.0)
        if (at - obs['time']).total_seconds() > stale_limit:
            return 'Stale', len(obs[track_key])
        return 'Live', len(obs[track_key])

    def snapshot(self, at):
        """Return live dashboard projection backed by real ROI observations and SQLite."""
        from core.workflow_steps import project
        from core.visit_details import visit_details
        with self.db.connect() as conn:
            combined_row = conn.execute('SELECT * FROM combined_sessions ORDER BY rowid DESC LIMIT 1').fetchone()
            baselines = {r['zone_id']: r['known'] for r in conn.execute('SELECT * FROM occupancy_baselines')}
            open_visits = conn.execute('SELECT * FROM visits WHERE exit IS NULL ORDER BY entry ASC').fetchall()
            if self.monitoring_session_id:
                events = list(self.session_events[-50:])
                evidence_rows = list(self.session_evidence)
                visit_rows = [dict(r) for r in conn.execute(
                    "SELECT v.* FROM visits v JOIN monitoring_session_links l "
                    "ON l.record_id=v.id AND l.kind='visit' WHERE l.session_id=? ORDER BY v.entry",
                    (self.monitoring_session_id,))]
            elif self.monitoring_stopped:
                events = []
                evidence_rows = []
                visit_rows = []
            else:
                events = [dict(r) for r in conn.execute('SELECT * FROM tracking_events ORDER BY rowid DESC LIMIT 50')]
                events.reverse()
                evidence_rows = [dict(r) for r in conn.execute('SELECT journey_id,visit_id,time,kind,path FROM evidence_records WHERE available=1 ORDER BY rowid DESC LIMIT 200')]
                visit_rows = []
        vault_zones = [z for z, v in self.zones.items() if v.get('zone_type') == 'vault_inside']
        branch_zones = [z for z, v in self.zones.items() if v.get('zone_type') == 'branch_entrance']
        inside = max(0, sum(self.occupancy(z) for z in vault_zones))
        branch = sum(self.occupancy(z) for z in branch_zones)
        branch_known = bool(branch_zones) and all(baselines.get(z) for z in branch_zones)
        branch_occupancy = branch if branch_known else None

        camera_counts = {}
        for camera, source in self.cfg['cameras'].items():
            zone = self.cameras.get(camera)
            kind = category(source, self.zones.get(zone, {}).get('zone_type'))
            if kind == 'inside' and self.zones.get(zone, {}).get('zone_type') != 'vault_inside':
                kind = 'exclude'
            key = 'inside_tracks' if kind == 'inside' else 'outside_tracks'
            status, value = self._zone_obs_status([camera], key, at)
            camera_counts[camera] = dict(category=kind, count=value if status == 'Live' else 0, status=status,
                                         required=source.get('type') != 'disabled' and kind != 'exclude',
                                         name=source.get('name', camera),
                                         area=source.get('zone_id') or zone or camera)
        totals = aggregate(camera_counts)
        outside_status, live_outside = totals['outside']['status'], totals['outside']['count']
        inside_status, observed_inside = totals['inside']['status'], totals['inside']['count']
        inside_discrepancy = inside_status == 'Live' and observed_inside != inside

        unsuccessful = ('missing', 'failed', 'lost', 'cancelled', 'unresolved', 'violation', 'unavailable', 'disconnected')
        evidence_by_journey = {r.get('journey_id'): r['path'] for r in evidence_rows if r.get('journey_id') and r.get('path')}
        timeline = [
            dict(
                id=e['id'], time=e['time'], name=e['event'].replace('_', ' ').title(),
                status='INCOMPLETE' if any(word in e['event'] for word in unsuccessful) else 'DONE',
                person=e.get('journey_id') or '', camera=e.get('camera_id') or '',
                evidence=evidence_by_journey.get(e.get('journey_id'), ''), remarks='',
            )
            for e in events
        ]

        if self.monitoring_session_id and self.monitoring_start:
            elapsed = max(0.0, (at.astimezone() - self.monitoring_start.astimezone()).total_seconds())
            s = dict(id=self.monitoring_session_id, mode=self.monitoring_mode, start=self.monitoring_start.isoformat(), end=None,
                     entries=self.session_entries, exits=self.session_exits, status='ACTIVE',
                     persons=[], events=timeline)
        elif self.monitoring_stopped:
            elapsed = 0.0
            s = None
        else:
            s = dict(combined_row) if combined_row else {}
            elapsed = 0.0
            if s:
                elapsed = max(0.0, ((datetime.fromisoformat(s['end']) if s.get('end') else at) - datetime.fromisoformat(s['start'])).total_seconds())
                s['persons'] = []
                s['events'] = timeline

        entry_time_unknown = inside > 0 and not open_visits
        dwell_seconds = 0.0
        if open_visits:
            dwell_seconds = max(0.0, (at.astimezone() - datetime.fromisoformat(open_visits[0]['entry']).astimezone()).total_seconds())
        elif self.monitoring_session_id and self.monitoring_start and not entry_time_unknown:
            dwell_seconds = elapsed

        face_card_by_person = {}
        entry_exit_snaps = []
        for rec in evidence_rows:
            kind = rec.get('kind', '')
            if kind in ('entry', 'exit', 'zone_entry', 'zone_exit'):
                entry_exit_snaps.append(dict(rec))
            jid = rec.get('journey_id')
            if not jid:
                continue
            card = face_card_by_person.setdefault(jid, dict(
                id=jid, arrived=rec['time'], person_path='', card_path='', face_path='',
                card_time=None, face_time=None, status='PENDING',
            ))
            if kind in ('arrival', 'approach') and not card['person_path']:
                card['person_path'] = rec['path']
                card['arrived'] = rec['time']
            elif kind == 'card':
                card['card_path'] = rec['path']
                card['card_time'] = rec['time']
            elif kind == 'face':
                card['face_path'] = rec['path']
                card['face_time'] = rec['time']
            if card['face_path'] and card['card_path']:
                card['status'] = 'DONE'
            elif card['face_path'] or card['card_path']:
                card['status'] = 'IN PROGRESS'
        face_card_snaps = list(face_card_by_person.values())
        if s is not None:
            s['persons'] = face_card_snaps

        workflows = {}
        workflow_labels = {}
        seen_journeys = []
        for e in events:
            jid = e.get('journey_id')
            if jid and jid not in seen_journeys:
                seen_journeys.append(jid)
        for p in self.tracks.values():
            if not p['lost'] and p['id'] not in seen_journeys:
                seen_journeys.append(p['id'])
        track_by_jid = {p['id']: p for p in self.tracks.values()}
        rfid_enabled = any(r.get('enabled', True) for r in self.readers.values())
        rfid_ok = ('inactive' if self.monitoring_mode == CAMERA and self.monitoring_session_id else
                   any(r.get('enabled', True) and self.reader_online.get(r['id'], False if self.monitoring_session_id else True)
                       for r in self.readers.values()) if rfid_enabled else True)
        for idx, jid in enumerate(seen_journeys, start=1):
            tinfo = track_by_jid.get(jid, {})
            face_ok = tinfo.get('face_available') is not False
            card_ok = tinfo.get('card_available') is not False
            workflow_labels[jid] = f"Person {idx} ({tinfo.get('camera', 'cam')}:{tinfo.get('track', jid[-4:])})" if tinfo else f"Person {idx} ({jid[-6:]})"
            workflows[jid] = project(jid, events, evidence=evidence_rows,
                                     face_available=face_ok, card_available=card_ok, rfid_available=rfid_ok)

        instruction = 'Monitoring stopped' if self.monitoring_stopped else ('ONE PERSON INSIDE' if inside == 1 else 'Monitoring active')
        presenting = next((p for p in self.tracks.values() if not p['lost'] and p.get('scanning')), None)
        if presenting and not self.monitoring_stopped:
            kinds = {row['kind'] for row in evidence_rows if row['journey_id'] == presenting['id']}
            if 'face' not in kinds:
                instruction = ('Card candidate captured. Look towards the camera.'
                               if 'card_candidate' in kinds else 'Look towards the camera')
            elif 'card' in kinds:
                instruction = 'Face captured. Card captured.'
            elif 'card_candidate' in kinds:
                instruction = 'Face captured. Card requires review.'
            elif presenting.get('card_visible'):
                instruction = 'Hold the card steady'
            else:
                instruction = 'Face captured. Show your ID card beside your face.'
        if not self.monitoring_stopped and inside_discrepancy:
            instruction += f' | Inside discrepancy: observed {observed_inside} vs crossing {inside}'
        if not self.monitoring_stopped and any(not p.get('card_available', False) for p in self.tracks.values() if not p['lost']):
            instruction += ' | Card capture unavailable'
        return dict(
            session=s or None,
            combined_session=dict(combined_row) if combined_row else None,
            duration=elapsed,
            occupied=dwell_seconds,
            entry_time_unknown=entry_time_unknown,
            stays={},
            visible=live_outside or 0,
            vault_visible=sum(self.observed_counts.get(z, 0) for z in vault_zones),
            instruction=instruction,
            workflow='STOPPED' if self.monitoring_stopped else 'ACTIVE',
            live_inside=observed_inside,
            camera_counts=camera_counts,
            count_totals=totals,
            observed_inside=observed_inside,
            inside_status=inside_status,
            inside_discrepancy=inside_discrepancy,
            live_outside=live_outside,
            outside_status=outside_status,
            outside_estimated=False,
            branch_occupancy=branch_occupancy,
            phase2=True,
            events=timeline,
            workflows=workflows,
            workflow_labels=workflow_labels,
            evidence_records=evidence_rows,
            entry_exit_snaps=entry_exit_snaps,
            visit_details=visit_details(visit_rows, evidence_rows, events, at),
            face_card_snaps=face_card_snaps,
        )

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
                vid = self.store.uid()
                conn.execute('INSERT INTO violations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                             (vid, at.isoformat(), p['zone'], p['camera'], p.get('id'), visit,
                              rule['id'], rule['version'], rule['severity'], self.store.json(rule['conditions']),
                              self.store.json(context), 'OPEN', ''))
                if self.monitoring_session_id:
                    conn.execute('INSERT OR IGNORE INTO monitoring_session_links VALUES (?,?,?)',
                                 (self.monitoring_session_id, 'violation', vid))
                    self.session_violations += 1
                if visit:
                    conn.execute("UPDATE visits SET compliance='NON_COMPLIANT' WHERE id=?", (visit,))
            if self.monitoring_session_id:
                self.db.update_monitoring_session(self.monitoring_session_id, violations=self.session_violations)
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
