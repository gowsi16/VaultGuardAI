"""Explicit development event replay into an isolated database, without fabricated images.

Usage: python -m services.replay events.json --output ./replay-output
"""
import argparse
from datetime import datetime
import json
from pathlib import Path

from config import default_config
from database.database_manager import Database
from core.person_monitor import PersonMonitor
from services.evidence_service import EvidenceService
from services.rfid import Read


def replay(path, output):
    document = json.loads(Path(path).read_text(encoding='utf-8'))
    events = document['events']
    if len(events) > 100000:
        raise ValueError('Replay is limited to 100000 events.')
    root = Path(output) / 'event-replay'
    if (root/'vault.sqlite3').exists():
        raise ValueError('Choose a new replay output directory; existing records will not be overwritten.')
    cfg = default_config()
    for camera in cfg['cameras'].values(): camera['type'] = 'file'
    db = Database(root); evidence = EvidenceService(db)
    try:
        monitor = PersonMonitor(cfg, db, evidence)
        for employee in document.get('employees', []): monitor.store.save('employees', employee, 'development replay')
        for reader in document.get('readers', []):
            if reader['type'] != 'simulator': raise ValueError('Replay accepts simulator readers only.')
            monitor.store.save('rfid_readers', reader, 'development replay')
        monitor.reload()
        previous = None
        for event in events:
            at = datetime.fromisoformat(event['time'])
            if at.tzinfo is None or previous and at < previous:
                raise ValueError('Replay timestamps must be timezone-aware and ordered.')
            previous = at
            kind = event['event']
            if kind == 'rfid':
                monitor.rfid(Read(event['reader'], event['uid'], at, simulated=True)); continue
            camera = event.get('camera', 'vault'); local = str(event.get('track', '1')); key = (camera,local)
            if kind == 'detected':
                p = monitor._journey(camera, local, at); p['scanning'] = bool(event.get('scanning', False)); monitor.tracks[key] = p
            elif kind in ('entry', 'exit', 'lost', 'scanning'):
                p = monitor.tracks[key]; p['seen'] = at
                if kind == 'lost': monitor.lose(p, at)
                elif kind == 'scanning': p['scanning'] = bool(event['inside'])
                else: monitor.cross(p, kind.upper(), at)
            elif kind == 'camera_offline': monitor.health(camera, 'Offline', at)
            elif kind == 'camera_online': monitor.health(camera, 'Live', at)
            elif kind == 'tick': monitor.tick(at)
            else: raise ValueError('Unsupported replay event: ' + kind)
        db.audit('SIMULATED_REPLAY_COMPLETED', str(len(events)))
        return str(db.path)
    finally:
        evidence.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('events'); parser.add_argument('--output', required=True)
    args = parser.parse_args()
    print(replay(args.events, args.output))
