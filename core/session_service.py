"""Serialize state changes and commit them before advancing to the next inference batch."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Lock
from time import monotonic
import logging

from PySide6.QtCore import QObject, Signal

from core.session_manager import SessionManager
from services.evidence_service import EvidenceService
from core.person_monitor import PersonMonitor


class Journal:
    def __init__(self, db):
        self.db = db
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="sqlite")

    def get(self):
        return self.pool.submit(self.db.get).result()

    def next_id(self, at):
        return self.pool.submit(self.db.next_id, at).result()

    def save(self, session):
        self.pool.submit(self.db.save, session).result()


class SessionService(QObject):
    changed = Signal(dict)
    finished = Signal(str)
    failed = Signal(str)
    action_event = Signal(dict)

    def __init__(self, cfg, db):
        super().__init__()
        self.cfg = cfg
        self.journal = Journal(db)
        self.evidence = EvidenceService(db)
        self.replay = any(c["type"] == "file" for c in cfg["cameras"].values())
        self.worker = ThreadPoolExecutor(1, thread_name_prefix="sessions")
        self.lock = Lock()
        self.interruptions = {}
        self.last_state = None
        self.last_tick = 0
        self.manager = None
        self.next_cleanup = 0

    def initialize(self):
        return self.worker.submit(self._initialize).result()

    def _initialize(self):
        self.person_monitor = PersonMonitor(self.cfg, self.journal.db, self.evidence)
        self.person_monitor.action_event = self.action_event.emit
        self.manager = SessionManager(self.cfg, self.journal, self.evidence.save, self.finished.emit)
        if self.manager.s and self.replay:
            self.manager.interrupt_replay()
        if self.manager.s:
            self.changed.emit(self.manager.snapshot(datetime.now().astimezone()))
        return len(self.manager.s["persons"]) if self.manager.s else 0

    def interrupt(self, name, status):
        with self.lock:
            self.interruptions[name] = (status, datetime.now().astimezone())

    def cycle(self, batch):
        return self.worker.submit(self._cycle, batch).result()

    def _cycle(self, batch):
        if monotonic() >= self.next_cleanup:
            self.next_cleanup = monotonic() + 86400
            try:
                self.evidence.retain(self.cfg["system"]["retention_days"])
            except Exception as exc:
                logging.warning("Retention failed (%s)", type(exc).__name__)
                self.failed.emit("Retention cleanup failed. Check local storage permissions.")
        mgr = self.manager
        with self.lock:
            gaps, self.interruptions = self.interruptions, {}
        now = datetime.now().astimezone()
        ended = False
        valid_batch = dict(batch)
        for name, (status, when) in gaps.items():
            self.person_monitor.health(name, status, when)
            if self.replay and status == "Ended" and (self.cfg["system"]["video_mode"] or name == "vault"):
                ended = True
                continue
            if name in valid_batch and valid_batch[name].time <= when:
                del valid_batch[name]
            if name in ('entrance', 'vault'):
                mgr.disconnect(name, mgr.last_time if self.replay and mgr.last_time else when)
        self.person_monitor.observe(valid_batch)
        if not valid_batch and not self.replay:
            self.person_monitor.tick(now)
        valid_batch = {k: v for k, v in valid_batch.items() if k in ('entrance', 'vault')}
        if valid_batch:
            state = mgr.process(valid_batch)
        else:
            if not gaps and (not mgr.s or self.replay or monotonic() - self.last_tick < 1):
                return self.manager.snapshot(now)
            state = mgr.snapshot(mgr.last_time if self.replay and mgr.last_time else now)
        # Playback may hit EOF while inference is still processing the final pair.
        if ended and mgr.s:
            mgr.interrupt_replay()
            state = mgr.snapshot(mgr.last_time or now)
        s = state["session"] or {}
        key = (s.get("id"), len(s.get("events", ())), state["instruction"], state["workflow"],
               state["visible"], state["vault_visible"], int(state["duration"]), int(state["occupied"]),
               len(state["stays"]))
        if self.last_state != key:
            self.changed.emit(state)
            self.last_state = key
            self.last_tick = monotonic()
        return state

    def stop(self):
        if self.replay and self.manager and self.manager.s:
            self.worker.submit(self.manager.interrupt_replay).result()
        self.worker.shutdown()
        self.evidence.close()
        self.journal.pool.shutdown()
