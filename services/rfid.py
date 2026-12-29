"""Reader contracts. Unsupported hardware fails explicitly, without invented protocols."""
from dataclasses import dataclass
from datetime import datetime
from queue import Queue, Empty
from typing import Protocol


@dataclass(frozen=True)
class Read:
    reader_id: str
    uid: str
    time: datetime
    antenna: str = ''
    strength: float | None = None
    simulated: bool = False


class Reader(Protocol):
    def connect(self): ...
    def poll(self) -> Read | None: ...
    def close(self): ...


class InputReader:
    """Bounded input for keyboard wedges and explicitly simulated development reads."""
    def __init__(self, config):
        self.config = config
        self.queue = Queue(128)
        self.connected = False

    def connect(self):
        self.connected = True

    def inject(self, uid, at=None, antenna='', strength=None):
        if not self.connected or not uid.strip() or len(uid) > 256:
            raise ValueError('Reader is disconnected or tag is invalid.')
        self.queue.put_nowait(Read(self.config['id'], uid.strip(), at or datetime.now().astimezone(),
                                  antenna, strength, self.config['type'] == 'simulator'))

    def poll(self):
        try:
            return self.queue.get_nowait()
        except Empty:
            return None

    def close(self):
        self.connected = False


class UnconfiguredHardware:
    def __init__(self, config):
        self.config = config

    def connect(self):
        raise RuntimeError('Hardware protocol/SDK adapter required. See docs/PHASE2.md.')

    def poll(self):
        return None

    def close(self):
        pass


FACTORIES = {'simulator': InputReader, 'keyboard': InputReader}


def create_reader(config):
    return FACTORIES.get(config['type'], UnconfiguredHardware)(config)


class ReaderWorker:
    """One bounded, independent polling thread per reader. Adapters must use bounded I/O."""
    def __init__(self, config, factory=create_reader):
        from threading import Event, Thread
        self.config = config
        self.adapter = factory(config)
        self.events = Queue(128)
        self.commands = Queue(32)
        self.stopping = Event()
        self.thread = Thread(target=self.run, name='rfid-'+config['id'], daemon=True)
        self.status = 'Disconnected'
        self.dropped = 0

    def start(self):
        self.thread.start()

    def publish(self, kind, value):
        from queue import Full
        try:
            self.events.put_nowait((kind,value))
        except Full:
            self.dropped += 1

    def inject(self, uid):
        if self.config['type'] not in ('keyboard','simulator'):
            raise ValueError('This reader does not support keyboard input.')
        self.commands.put_nowait(uid)

    def poll(self):
        try:
            return self.events.get_nowait()
        except Empty:
            return None

    def run(self):
        backoff = max(.25, self.config.get('reconnect_seconds',3))
        while not self.stopping.is_set():
            try:
                self.status = 'Connecting'
                self.publish('status',self.status)
                self.adapter.connect()
                self.status = 'Connected'
                self.publish('status',self.status)
                backoff = max(.25,self.config.get('reconnect_seconds',3))
                while not self.stopping.is_set():
                    try:
                        uid = self.commands.get_nowait()
                    except Empty:
                        uid = None
                    if uid is not None:
                        self.adapter.inject(uid)
                    read = self.adapter.poll()
                    if read:
                        if read.reader_id != self.config['id'] or read.time.tzinfo is None:
                            raise ValueError('Reader returned invalid provenance.')
                        self.publish('read',read)
                    self.stopping.wait(.02)
            except Exception:
                self.status = 'Unavailable: configure documented SDK adapter' if isinstance(self.adapter,UnconfiguredHardware) else 'Disconnected'
                self.publish('status',self.status)
            finally:
                try:
                    self.adapter.close()
                except Exception:
                    pass
            if self.stopping.wait(min(60,backoff)):
                break
            backoff = min(60,backoff*2)

    def close(self):
        self.stopping.set()
        if self.thread.is_alive():
            self.thread.join(timeout=5)
        if self.thread.is_alive():
            self.status = 'Reader worker failed to stop; SDK timeout required'
