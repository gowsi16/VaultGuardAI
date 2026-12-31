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
        self.worker_lock = Lock()
        self.op_locks = {}
        self.stopping = Event()
        self.terminated = Event()
        self.consumed = Event()
        self.lock = Lock()
        self.frames = {}
        self.pending = set()
        self.sequences = dict.fromkeys(self.cameras, 0)
        self.dropped = dict.fromkeys(self.cameras, 0)
        self.samples = {name: deque(maxlen=240) for name in self.cameras}

    def start(self):
        with self.worker_lock:
            self.workers = [w for w in self.workers if w.isRunning()]
            self.stopping.clear()
            if self.synchronized:
                if any(isinstance(w, PlaybackWorker) for w in self.workers):
                    return
                for worker in list(self.workers):
                    worker.cancelled.set()
                for worker in list(self.workers):
                    worker.wait()
                self.workers.clear()
                enabled = {k: v for k, v in self.cameras.items() if v['type'] != 'disabled'}
                if enabled:
                    worker = PlaybackWorker(self, enabled, self.inference_fps)
                    self.workers.append(worker)
                    worker.start()
                return
            running = {getattr(w, 'name', None) for w in self.workers}
            for name, camera in self.cameras.items():
                if name in running:
                    continue
                if camera["type"] == "disabled":
                    self.connection(name, "Disabled", "Disabled in camera configuration")
                else:
                    worker = CameraWorker(self, name, camera)
                    self.workers.append(worker)
                    worker.start()

    def shutdown(self):
        self.terminated.set()
        self.stop()

    def stop(self):
        self.stopping.set()
        self.consumed.set()
        with self.worker_lock:
            workers = list(self.workers)
            self.workers.clear()
        for worker in workers:
            worker.wait()
        with self.lock:
            self.frames.clear()
            self.pending.clear()
            for samples in self.samples.values():
                samples.clear()

    def stop_owned(self, owned):
        """Stop capture workers started by a monitoring session, retaining manual previews."""
        with self.worker_lock:
            selected = [worker for worker in self.workers if worker in owned]
            for worker in selected:
                worker.cancelled.set()
                self.workers.remove(worker)
        for worker in selected:
            worker.wait()
        names = {getattr(worker, 'name', None) for worker in selected}
        with self.lock:
            for name in names:
                if name in self.frames:
                    self.frames.pop(name, None)
                    self.pending.discard(name)

    def connection(self, name, state, details):
        if state != "Live":
            with self.lock:
                self.pending.discard(name)
                self.frames.pop(name, None)
                if name in self.samples:
                    self.samples[name].clear()
        if not self.stopping.is_set() and not self.terminated.is_set():
            self.status.emit(name, state, details)

    def publish(self, images, stamp):
        rates = {}
        now = monotonic()
        with self.lock:
            for name, frame in images.items():
                self.sequences[name] = self.sequences.get(name, 0) + 1
                self.frames[name] = (self.sequences[name], stamp, frame)
                if name in self.pending:
                    self.dropped[name] = self.dropped.get(name, 0) + 1
                self.pending.add(name)
                samples = self.samples.setdefault(name, deque(maxlen=240))
                samples.append(now)
                while len(samples) > 2 and now - samples[0] > 2:
                    samples.popleft()
                rates[name] = self._rate(name)
        return rates

    def latest(self, name):
        """Return a preview reference. Consumers must treat the image as read-only."""
        with self.lock:
            return self.frames.get(name)

    def _stop_worker(self, name):
        removed = []
        with self.worker_lock:
            for worker in list(self.workers):
                if getattr(worker, 'name', None) == name:
                    worker.cancelled.set()
                    self.workers.remove(worker)
                    removed.append(worker)
        for worker in removed:
            worker.wait()

    def _op_lock(self, name):
        with self.worker_lock:
            return self.op_locks.setdefault(name, Lock())

    def reconnect(self, name, camera_cfg=None, allow_direct_url=False):
        if self.synchronized:
            raise ValueError('Restart monitoring to restart synchronized playback.')
        if self.terminated.is_set():
            return
        with self._op_lock(name):
            self.stopping.clear()
            if camera_cfg is not None:
                with self.lock:
                    self.cameras[name] = deepcopy(camera_cfg)
                    self.sequences.setdefault(name, 0)
                    self.dropped.setdefault(name, 0)
                    self.samples.setdefault(name, deque(maxlen=240))
            if name not in self.cameras:
                return
            self._stop_worker(name)
            if self.terminated.is_set() or self.stopping.is_set():
                return
            camera = deepcopy(self.cameras[name])
            if camera['type'] == 'disabled':
                self.connection(name, 'Disabled', 'Disabled in camera configuration')
                return
            self.connection(name, 'Connecting', 'Operator requested connection')
            worker = CameraWorker(self, name, camera, allow_direct_url=allow_direct_url)
            with self.worker_lock:
                if self.terminated.is_set() or self.stopping.is_set():
                    return
                self.workers.append(worker)
                worker.start()

    def disconnect(self, name, reason='Disconnected by operator'):
        if self.synchronized:
            raise ValueError('Individual disconnection is unavailable in synchronized playback.')
        with self._op_lock(name):
            self._stop_worker(name)
            self.connection(name, 'Disconnected', reason)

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
                           'frame_age': max(0,monotonic()-self.samples[name][-1]) if self.samples[name] else None,
                           'worker_alive':any(getattr(w,'name',None)==name and w.isRunning() for w in self.workers),
                           "queue": int(name in self.pending)} for name in self.cameras}
