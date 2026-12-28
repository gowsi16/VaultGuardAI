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
        raise RuntimeError('Hardware protocol/SDK adapter required. See docs/ENTERPRISE.md.')

    def poll(self):
        return None

    def close(self):
        pass


FACTORIES = {'simulator': InputReader, 'keyboard': InputReader}


def create_reader(config):
    return FACTORIES.get(config['type'], UnconfiguredHardware)(config)
