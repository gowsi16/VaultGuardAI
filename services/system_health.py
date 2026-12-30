"""Independent, failure-tolerant system health sampling."""
import logging
import shutil
from time import monotonic

import psutil


def collect(snapshot, db):
    values = {}

    def sample(name, function, fallback='Unavailable'):
        try:
            values[name] = function()
        except Exception:
            logging.exception('System health metric %s failed', name)
            values[name] = fallback

    sample('cpu_percent', lambda: round(psutil.cpu_percent(), 1))
    sample('ram_percent', lambda: round(psutil.virtual_memory().percent, 1))
    sample('process_ram_mib', lambda: round(psutil.Process().memory_info().rss / 1048576, 1))
    sample('disk_free_gib', lambda: round(shutil.disk_usage(db.directory).free / 1073741824, 2))
    sample('disk_used_gib', lambda: round(shutil.disk_usage(db.directory).used / 1073741824, 2))
    sample('uptime_seconds', lambda: round(monotonic() - snapshot['started_at']))

    def database_status():
        with db.connect() as conn:
            conn.execute('SELECT 1').fetchone()
        return 'Available'

    sample('database', database_status, 'Offline')
    for name in ('camera_status', 'capture_fps', 'inference_fps', 'model_status',
                 'rfid_status', 'recording_status', 'worker_status'):
        sample(name, lambda key=name: snapshot[key], 'Unavailable')
    return values
