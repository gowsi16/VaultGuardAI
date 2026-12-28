"""Thread-safe single-slot mailboxes for capture, inference and UI previews."""
from collections import deque
from copy import deepcopy
from threading import Event, Lock
from time import monotonic

from PySide6.QtCore import QObject, Signal

from .camera_worker import CameraWorker, PlaybackWorker


class CameraManager(QObject):
    status = Signal(str, str, str)

    def __init__(self, cfg):
        super().__init__()
        self.cameras = deepcopy(cfg["cameras"])
        self.synchronized = cfg["system"]["video_mode"]
        self.inference_fps = cfg["system"]["inference_fps"]
        self.workers = []
        self.stopping = Event()
        self.consumed = Event()
        self.lock = Lock()
        self.frames = {}
        self.pending = set()
        self.sequences = dict.fromkeys(self.cameras, 0)
        self.dropped = dict.fromkeys(self.cameras, 0)
        self.samples = {name: deque(maxlen=240) for name in self.cameras}

    def start(self):
        if self.workers:
            return
        self.stopping.clear()
        if self.synchronized:
            enabled = {k: v for k, v in self.cameras.items() if v['type'] != 'disabled'}
            if enabled:
                self.workers.append(PlaybackWorker(self, enabled, self.inference_fps))
        else:
            for name, camera in self.cameras.items():
                if camera["type"] == "disabled":
                    self.connection(name, "Disabled", "Disabled in camera configuration")
                else:
                    self.workers.append(CameraWorker(self, name, camera))
        for worker in self.workers:
            worker.start()

    def stop(self):
        self.stopping.set()
        self.consumed.set()
        for worker in self.workers:
            worker.wait()
        self.workers.clear()
        with self.lock:
            self.frames.clear()
            self.pending.clear()
            for samples in self.samples.values():
                samples.clear()

    def connection(self, name, state, details):
        if state != "Live":
            with self.lock:
                self.pending.discard(name)
                self.frames.pop(name, None)
                self.samples[name].clear()
        if not self.stopping.is_set():
            self.status.emit(name, state, details)

    def publish(self, images, stamp):
        rates = {}
        now = monotonic()
        with self.lock:
            for name, frame in images.items():
                self.sequences[name] += 1
                self.frames[name] = (self.sequences[name], stamp, frame)
                if name in self.pending:
                    self.dropped[name] += 1
                self.pending.add(name)
                samples = self.samples[name]
                samples.append(now)
                while len(samples) > 2 and now - samples[0] > 2:
                    samples.popleft()
                rates[name] = self._rate(name)
        return rates

    def latest(self, name):
        """Return a preview reference. Consumers must treat the image as read-only."""
        with self.lock:
            return self.frames.get(name)

    def reconnect(self, name):
        if self.synchronized:
            raise ValueError('Restart monitoring to restart synchronized playback.')
        if self.stopping.is_set() or name not in self.cameras:
            return
        for worker in list(self.workers):
            if getattr(worker, 'name', None) == name:
                worker.cancelled.set(); worker.wait(); self.workers.remove(worker)
        self.connection(name, 'Connecting', 'Operator requested reconnection')
        if self.cameras[name]['type'] != 'disabled':
            worker = CameraWorker(self, name, self.cameras[name]); self.workers.append(worker); worker.start()

    def disconnect(self, name):
        if self.synchronized:
            raise ValueError('Simulated individual disconnection is unavailable in synchronized playback.')
        for worker in list(self.workers):
            if getattr(worker, 'name', None) == name:
                worker.cancelled.set(); worker.wait(); self.workers.remove(worker)
        self.connection(name, 'Offline', 'DEVELOPMENT: simulated disconnection; use Reconnect to restore')

    def take(self):
        """Nonblocking, single-consumer read. Synchronized tests yield pairs or nothing."""
        with self.lock:
            batch = {name: self.frames[name] for name in self.cameras if name in self.pending}
            self.pending.clear()
            if self.synchronized and batch:
                self.consumed.set()
            return batch

    def _rate(self, name):
        samples = self.samples[name]
        if len(samples) < 2 or samples[-1] <= samples[0]:
            return 0.0
        return (len(samples) - 1) / (samples[-1] - samples[0])

    def stats(self):
        with self.lock:
            return {name: {"fps": self._rate(name), "dropped": self.dropped[name],
                           "queue": int(name in self.pending)} for name in self.cameras}
