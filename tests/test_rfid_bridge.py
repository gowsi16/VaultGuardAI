import pytest
from services.rfid_bridge import parse_bridge_line, CF81xReader
from services.rfid import Read, ReaderWorker
from datetime import datetime, timezone
from time import monotonic, sleep


def test_bridge_json_validation():
    assert parse_bridge_line('{"type":"tag","tid":"000012","antenna":2,"rssi":-51}')['tid'] == '000012'
    with pytest.raises(ValueError):
        parse_bridge_line('{"type":"tag","tid":"abc","antenna":9}')
    with pytest.raises(ValueError):
        parse_bridge_line('not json')


def test_bridge_event_preserves_tid_and_antenna():
    reader = CF81xReader(dict(id='r1'))
    reader.events.put(dict(type='tag',tid='000012',antenna=3,rssi=-55))
    read = reader.poll()
    assert isinstance(read, Read)
    assert (read.uid, read.tid, read.antenna, read.strength) == ('000012','000012','3',-55)


def test_bridge_crash_raises_for_worker_recovery():
    class Crashed:
        def poll(self): return 1
    reader = CF81xReader(dict(id='r1'))
    reader.process = Crashed()
    with pytest.raises(RuntimeError, match='exited'):
        reader.poll()


def test_worker_recovers_after_adapter_crash():
    class Flaky:
        attempts = 0
        delivered = False
        def __init__(self, config): self.config=config
        def connect(self): self.attempts += 1
        def poll(self):
            if self.attempts == 1: raise RuntimeError('bridge crashed')
            if not self.delivered:
                self.delivered = True
                return Read(self.config['id'],'0001',datetime.now(timezone.utc),tid='0001')
        def close(self): pass
    worker=ReaderWorker(dict(id='r1',type='cf81x',reconnect_seconds=.25),Flaky)
    worker.start()
    seen=[]; deadline=monotonic()+3
    while monotonic()<deadline and not any(k=='read' for k,_ in seen):
        item=worker.poll()
        if item: seen.append(item)
        sleep(.02)
    worker.close()
    assert worker.adapter.attempts >= 2
    assert any(k=='read' for k,_ in seen)
