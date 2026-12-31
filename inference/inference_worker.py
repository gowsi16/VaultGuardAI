"""One model owner, two independent trackers, bounded handoff to session processing."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
import logging
import os
from threading import Event
from time import monotonic

import numpy as np
from PySide6.QtCore import QThread, Signal

from config import default_config
from inference.person_detector import PersonDetector
from inference.person_tracker import PersonTracker
from inference.id_card_detector import IDCardDetector
from inference.card_candidate import CardCandidateDetector
from inference.face_detector import FaceDetector
from inference.door_detector import DoorDetector
from engines.entrance_engine import EntranceEngine, center, contains


@dataclass(slots=True)
class Observation:
    time: datetime
    frame: np.ndarray
    tracks: dict = field(default_factory=dict)
    confirmed: dict = field(default_factory=dict)
    detections: list = field(default_factory=list)
    cards: list = field(default_factory=list)
    faces: list = field(default_factory=list)
    door: str | None = None
    valid: bool = True
    card_available: bool = False
    face_available: bool = False
    candidates: list = field(default_factory=list)


class InferenceWorker(QThread):
    model_status = Signal(str, str)
    overlays = Signal(str, list)
    failure = Signal(str)
    performance = Signal(float, float)

    def __init__(self, root, cfg, cameras, sessions=None):
        super().__init__()
        self.root, self.cfg, self.cameras = root, cfg, cameras
        self.sessions = sessions
        self.stopping = Event()
        self.models = {}
        self.tracker = None
        self.entrance = EntranceEngine(cfg)
        self.captured = {}
        self.camera_metrics={}
        self.camera_samples={}
        self.card_candidates = CardCandidateDetector(
            cfg.get('card_capture', {}),
            [str(self.root / path) for path in cfg.get('card_capture', {}).get('references', [])])
        self.lost = {name: Event() for name in cfg["cameras"]}
        self.setObjectName("cpu-inference")

    def load(self):
        for name, factory in (("person", PersonDetector), ("id_card", IDCardDetector),
                              ("face", FaceDetector), ("door", DoorDetector)):
            if self.stopping.is_set():
                return
            try:
                model = factory(self.root, self.cfg)
                if model.status == "Loaded":
                    if name == "person":
                        self.tracker = PersonTracker(self.cfg)
                    self.models[name] = model
                status = model.status
            except Exception as exc:
                logging.error("Cannot initialize %s (%s)", name, type(exc).__name__)
                status = "Loading failed"
            self.model_status.emit(name, status)
        if "person" in self.models:
            # Ultralytics selects a new OpenMP thread count during model setup.
            # Leave capacity for decoding, storage and the GUI on compact CPUs.
            import torch
            torch.set_num_threads(max(1, min(4, (os.cpu_count() or 2) - 1)))

    def detect(self, name, image):
        detector = self.models.get(name)
        if detector is None:
            return None
        try:
            return detector.detect(image)
        except Exception as exc:
            logging.error("Inference failed for %s (%s)", name, type(exc).__name__)
            self.model_status.emit(name, "Loading failed")
            del self.models[name]
            return None

    def observe(self, frames, tracking):
        observations = {}
        futures = {}
        if self.cfg.get('_phase2') and hasattr(self.sessions,'person_monitor'):
            monitor=self.sessions.person_monitor
            frames=dict(sorted(frames.items(),key=lambda item: monitor.zones.get(monitor.cameras.get(item[0]),{}).get('zone_type')!='vault_entrance'))
        for name, (_, stamp, frame) in frames.items():
            started=monotonic()
            if self.lost[name].is_set():
                self.lost[name].clear()
                if self.tracker is not None:
                    self.tracker.reset(name)
                if name == "entrance":
                    self.entrance.reset(self.entrance.count)
            if self.cfg.get('_phase2') and 'person' in self.models and hasattr(self.models['person'],'options'):
                self.models['person'].options['imgsz']=self.cfg['cameras'][name].get('inference_resolution',640)
            detections = self.detect("person", frame)
            observations[name] = Observation(stamp, frame, valid=detections is not None)
            if detections is not None:
                observations[name].detections = detections
                futures[name] = tracking.submit(self.tracker.update, name, detections, frame.shape)
            from collections import deque
            samples=self.camera_samples.setdefault(name,deque(maxlen=30));samples.append(monotonic())
            self.camera_metrics[name]=dict(fps=(len(samples)-1)/(samples[-1]-samples[0]) if len(samples)>1 else 0,
                detector_latency_ms=(monotonic()-started)*1000,last_inference=stamp.isoformat())
        if "vault" in observations:
            vault = observations["vault"]
            vault.door = self.detect("door", vault.frame)
        for name, future in futures.items():
            observations[name].tracks = future.result()
        entrance = observations.get("entrance")
        if entrance and entrance.valid and not self.cfg.get('_phase2'):
            self.presentation(entrance)
        for name,obs in observations.items():
            if obs.valid and obs.tracks:
                if self.cfg.get('_phase2'):
                    monitor=getattr(self.sessions,'person_monitor',None)
                    zone=monitor.zones.get(monitor.cameras.get(name),{}) if monitor else {}
                    if zone.get('zone_type')=='vault_entrance':
                        self.evidence_observations(name,obs)
                else:
                    obs.cards = self.detect('id_card', obs.frame) or []
                    obs.faces = self.detect('face', obs.frame) or []
                obs.card_available = bool(self.card_candidates or 'id_card' in self.models)
                obs.face_available = 'face' in self.models
        return observations

    def evidence_observations(self,name,obs):
        height,width=obs.frame.shape[:2]
        for box in obs.tracks.values():
            x1,y1,x2,y2=map(int,box[:4])
            x1,y1=max(0,x1),max(0,y1);x2,y2=min(width,x2),min(height,y2)
            if x2<=x1 or y2<=y1:continue
            for face in self.detect('face',obs.frame[y1:y2,x1:x2]) or []:
                obs.faces.append((face[0]+x1,face[1]+y1,face[2]+x1,face[3]+y1,*face[4:]))
        # A trained detector, when configured and available, is authoritative for
        # card boxes. OpenCV candidates remain a separate review-only fallback.
        if 'id_card' in self.models:
            obs.cards.extend(self.detect('id_card', obs.frame) or [])
        region=self.cfg['roi'][name].get('presentation')
        monitor=getattr(self.sessions,'person_monitor',None)
        if monitor:
            region=next((r['points'] for r in monitor.regions if r['camera_id']==name and r['kind']=='presentation'),region)
        if region:
            x1=max(0,int(min(p[0] for p in region)*width));x2=min(width,int(max(p[0] for p in region)*width))
            y1=max(0,int(min(p[1] for p in region)*height));y2=min(height,int(max(p[1] for p in region)*height))
            if x2>x1 and y2>y1:
                for person in obs.tracks.values():
                    px=(person[0]+person[2])/2/width
                    py=(person[1]+person[3])/2/height
                    if not contains(region,(px,py)):
                        continue
                    for candidate in self.card_candidates.detect(obs.frame, person, obs.faces):
                        obs.candidates.append(candidate)
                        obs.cards.append(candidate['box'])

    def presentation(self, obs):
        shape = obs.frame.shape
        obs.confirmed = self.entrance.observe(obs.time, obs.tracks, shape)
        obs.tracks = self.entrance.visible.copy()
        roi = self.cfg["roi"].get("entrance")
        zone = (roi if isinstance(roi, dict) and "presentation" in roi else default_config()["roi"]["entrance"])["presentation"]
        needed = set()
        for pid, box in obs.confirmed.items():
            if contains(zone, center(box, shape)):
                needed.update({"card", "face"} - self.captured.get(pid, set()))
        if needed:
            # Card boxes also mask photographs while the person's face is pending.
            obs.cards = self.detect("id_card", obs.frame) or []
        if "face" in needed:
            obs.faces = self.detect("face", obs.frame) or []

    def show_tracks(self, observations):
        for name, obs in observations.items():
            boxes = [(*box, f'{name}:{key}', 'person') for key, box in obs.tracks.items()]
            if obs.candidates:
                boxes.extend((*candidate['box'][:4], candidate['status'], 'card') for candidate in obs.candidates)
            else:
                boxes.extend((*card[:4], 'ID card', 'card') for card in obs.cards)
            boxes.extend((*face[:4], 'Face', 'face') for face in obs.faces)
            self.overlays.emit(name, boxes)

    def run(self):
        try:
            if self.sessions:
                self.entrance.reset(self.sessions.initialize())
            self.load()
            with ThreadPoolExecutor(1, thread_name_prefix="bytetrack") as tracking:
                self.loop(tracking)
        except Exception as exc:
            logging.error("Pipeline halted (%s)", type(exc).__name__)
            self.failure.emit("Monitoring paused. Check model settings and storage, then restart.")

    def loop(self, tracking):
        interval = 1 / max(c.get('ai_fps', self.cfg['system']['inference_fps']) for c in self.cfg['cameras'].values())
        last = 0
        sampled = monotonic()
        idle_tick = 0
        count = 0
        camera_due = {}
        while not self.stopping.is_set():
            if not self.cameras.synchronized and self.stopping.wait(max(0, last + interval - monotonic())):
                break
            frames = self.cameras.take()
            if not self.cameras.synchronized:
                now = monotonic()
                frames = {k:v for k,v in frames.items() if now >= camera_due.get(k, 0)}
                for camera in frames:
                    camera_due[camera] = now + 1 / self.cfg['cameras'][camera].get('ai_fps', self.cfg['system']['inference_fps'])
            if not frames:
                if self.sessions and monotonic() >= idle_tick:
                    self.sessions.cycle({})
                    idle_tick = monotonic() + 0.2
                self.stopping.wait(0.01)
                continue
            last = monotonic()
            observations = self.observe(frames, tracking)
            latency_ms = (monotonic() - last) * 1000
            self.show_tracks(observations)
            if self.sessions:
                state = self.sessions.cycle(observations)
                session = state["session"] if state else None
                if session and session["status"] != "ACTIVE":
                    self.entrance.reset()
                    self.captured.clear()
                elif session:
                    self.captured = {
                        p["id"]: {kind for kind in ("card", "face") if p[kind + "_path"]}
                        for p in session["persons"]
                    }
            count += int(any(obs.valid for obs in observations.values()))
            now = monotonic()
            if now - sampled >= 1:
                if count:
                    self.performance.emit(count / (now - sampled), latency_ms)
                sampled = now
                count = 0

    def stop(self):
        self.stopping.set()
        self.wait()
