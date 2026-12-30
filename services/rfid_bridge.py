"""CF81x reader hosted in a separate Windows x86 process."""
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
from threading import Thread
from time import monotonic, sleep
from datetime import datetime

from services.rfid import Read

BRIDGE = Path(__file__).resolve().parents[1] / 'rfid_bridge' / 'vendor' / 'VaultRfidBridge.exe'


def parse_bridge_line(line):
    event = json.loads(line)
    if not isinstance(event, dict) or event.get('type') not in ('tag', 'status', 'inventory', 'error'):
        raise ValueError('Invalid bridge event')
    if event['type'] == 'tag' and (not isinstance(event.get('tid'), str) or not 1 <= int(event.get('antenna', 0)) <= 8):
        raise ValueError('Invalid tag event')
    return event


class CF81xReader:
    def __init__(self, config):
        self.config = config
        self.process = None
        self.events = Queue(128)
        self.connected = False
        self.inventory = False
        self.last_error = ''
        self.dropped = 0
        self.power_verified = False
        self.antenna_mask = None
        self.reader_power = None

    def _receive(self, process):
        for line in process.stdout:
            try:
                event = parse_bridge_line(line)
                if event['type'] == 'status':
                    self.connected = bool(event.get('connected'))
                    self.antenna_mask = event.get('antenna_mask', self.antenna_mask)
                    self.reader_power = event.get('power', self.reader_power)
                    if event.get('power_verified'):
                        self.power_verified = True
                elif event['type'] == 'inventory':
                    self.inventory = event.get('state') == 'running'
                elif event['type'] == 'error':
                    self.last_error = str(event.get('message', 'Reader error'))
                try:
                    self.events.put_nowait(event)
                except Full:
                    self.dropped += 1
            except (ValueError, TypeError):
                self.last_error = 'Malformed bridge response'
        self.connected = False
        self.inventory = False

    def connect(self):
        if os.name != 'nt':
            raise RuntimeError('CF81x SDK is Windows x86 only; Linux vendor SDK or protocol required.')
        if not BRIDGE.exists():
            raise RuntimeError('RFID bridge unavailable. Build rfid_bridge/build.cmd.')
        self.process = subprocess.Popen([str(BRIDGE)], cwd=str(BRIDGE.parent), stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                        encoding='utf-8', bufsize=1, creationflags=subprocess.CREATE_NO_WINDOW)
        process = self.process
        Thread(target=self._receive, args=(process,), daemon=True).start()
        Thread(target=lambda: [None for _ in process.stderr], daemon=True).start()
        self.command('connect', host=self.config.get('ip') or '', port=int(self.config.get('port') or 2022))
        deadline = monotonic() + max(3, float(self.config.get('timeout') or 3) + 1)
        while monotonic() < deadline:
            if self.connected:
                return
            if process.poll() is not None or self.last_error:
                break
            sleep(.05)
        error = self.last_error or 'RFID connection timed out'
        self.close()
        raise RuntimeError(error)

    def command(self, command, **values):
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError('RFID bridge stopped')
        self.process.stdin.write(json.dumps(dict(command=command, **values)) + '\n')
        self.process.stdin.flush()

    def start_inventory(self):
        ports = self.config.get('antennas') or [{'port': 1, 'enabled': True}]
        mask = sum(1 << (int(p['port']) - 1) for p in ports if p.get('enabled', True) and 1 <= int(p['port']) <= 8)
        self.command('start', antenna_mask=mask)

    def stop_inventory(self):
        self.command('stop')

    def set_power(self):
        self.power_verified = False
        antennas = {int(a['port']): a for a in self.config.get('antennas', [])}
        powers = [int(antennas.get(port, {}).get('power', 0)) for port in range(1, 9)]
        self.command('set_power', powers=powers)

    def poll(self):
        if self.process and self.process.poll() is not None:
            raise RuntimeError('RFID bridge exited')
        try:
            event = self.events.get_nowait()
        except Empty:
            return None
        if event['type'] == 'error':
            raise RuntimeError(event.get('message', 'RFID error'))
        if event['type'] != 'tag':
            return None
        return Read(self.config['id'], event['tid'], datetime.now().astimezone(),
                    str(event['antenna']), float(event['rssi']), False, tid=event['tid'])

    def close(self):
        process = self.process
        self.process = None
        if process is not None:
            try:
                if process.poll() is None:
                    process.stdin.write('{"command":"shutdown"}\n')
                    process.stdin.flush()
                    process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
                process.wait(timeout=2)
        self.connected = False
        self.inventory = False
