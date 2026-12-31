"""Bounded UI-to-worker commands; reader polling never waits on the GUI thread."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from time import monotonic
import getpass
import logging

from PySide6.QtCore import QObject, QTimer, Signal
from services.rfid import ReaderWorker
from services.enterprise_exports import export
from services.system_health import collect as collect_health
from core.monitoring_modes import CAMERA, RFID, uses_rfid


class EnterpriseRuntime(QObject):
    notice = Signal(str)
    summary_ready = Signal(dict)
    test_finished = Signal(str, bool, str)
    report_finished = Signal(str)
    report_error = Signal(str)

    def __init__(self, runtime):
        super().__init__(runtime)
        self.runtime = runtime
        self.pages = runtime.window.enterprise
        self.pending = []
        self.adapters = {}
        self.reader_owners = {}
        self.session_mode = None
        self.reader_status = {}
        self.reports = ThreadPoolExecutor(1, thread_name_prefix='individual-reports')
        self.health_pool = ThreadPoolExecutor(1, thread_name_prefix='system-health')
        self.camera_pool = ThreadPoolExecutor(2, thread_name_prefix='camera-ops')
        self.notice.connect(runtime.window.statusBar().showMessage)
        runtime.sessions.action_event.connect(self.action)
        self.timer = QTimer(self); self.timer.setInterval(250); self.timer.timeout.connect(self.poll)
        self.pages.rfid.injected.connect(self.inject)
        runtime.window.rfid_monitor.requested.connect(self.rfid_command)
        runtime.window.rfid_monitor.saved.connect(self.reload)
        for page in self.pages.config_pages:
            page.changed.connect(self.reload)
        self.pages.regions.changed.connect(self.reload)
        self.pages.people.association_requested.connect(self.associate)
        self.pages.visits.exit_requested.connect(self.resolve_exit)
        runtime.window.camera_page.test_requested.connect(self.test_camera)
        runtime.window.camera_page.connect_requested.connect(self.connect_camera)
        runtime.window.camera_page.disconnect_requested.connect(self.disconnect_camera)
        self.test_finished.connect(runtime.window.camera_page.set_test_result)
        for page in (self.pages.people, self.pages.visits):
            page.export_requested.connect(self.report)
        self.ready = False
        self.next_summary = 0
        self.summary_future = None
        self.summary_ready.connect(self.pages.overview.update_state)
        self.summary_ready.connect(self.live_overlays)
        self.pages.people.merge_requested.connect(self.merge)
        runtime.window.reports_page.requested.connect(self.phase2_report)
        self.report_finished.connect(self._on_report_finished)
        self.report_error.connect(self._on_report_error)
        self.automatic_future=None
        self.next_automatic=0
        self.started_at=monotonic()
        self.health_future = None
        self.next_health = 0
        self.next_rfid_tick = 0
        self.pages.health.refresh_requested.connect(self.refresh_health)
        self.timer.start()
        self.refresh_health()

    def refresh_health(self):
        if self.health_future is not None and not self.health_future.done():
            return
        runtime = self.runtime
        window = runtime.window

        def metric(name, function, fallback):
            try:
                return function()
            except Exception:
                logging.exception('System health snapshot %s failed', name)
                return fallback

        statuses = dict(window.camera_states)
        capture = metric('capture FPS', runtime.cameras.stats, {})
        inference = metric('inference FPS', lambda: dict(runtime.inference.camera_metrics), {})
        configured_readers = metric('RFID configuration',
                                    lambda: [r['id'] for r in self.pages.store.configs('rfid_readers')
                                             if r.get('enabled', True)], [])
        recorder = getattr(runtime.sessions, 'recording', None)
        snapshot = dict(
            started_at=self.started_at,
            camera_status={name: ('Not Configured' if cfg.get('type') == 'disabled' else
                                  'Idle' if statuses.get(name) == 'Stopped' else
                                  statuses.get(name, 'Offline'))
                           for name, cfg in runtime.cfg['cameras'].items()},
            capture_fps={name: ('Not Configured' if cfg.get('type') == 'disabled' else
                                round(capture.get(name, {}).get('fps', 0), 1) if statuses.get(name) == 'Live'
                                else 'Idle' if statuses.get(name) == 'Stopped' else 'Offline')
                         for name, cfg in runtime.cfg['cameras'].items()},
            inference_fps={name: (round(inference.get(name, {}).get('fps', 0), 1) if statuses.get(name) == 'Live'
                                  else 'Idle') for name in runtime.cfg['cameras']},
            model_status=dict(window.model_states) or {'models': 'Not Configured'},
            rfid_status=({name: self.reader_status.get(name, 'Idle') for name in configured_readers}
                         or {'readers': 'Not Configured'}),
            recording_status=metric('recording status',
                                    lambda: 'Running' if recorder and recorder.thread.is_alive() else 'Idle', 'Unavailable'),
            worker_status=dict(inference='Running' if runtime.inference.isRunning() else 'Idle',
                               cameras=(f"{sum(bool(s.get('worker_alive')) for s in capture.values())} running"
                                        if any(s.get('worker_alive') for s in capture.values()) else 'Idle'),
                               session='Running' if not runtime.sessions.worker._shutdown else 'Idle'),
        )
        self.health_future = self.health_pool.submit(collect_health, snapshot, runtime.db)
        self.next_health = monotonic() + 2

    def _poll_health(self):
        if self.health_future is not None and self.health_future.done():
            try:
                values = self.health_future.result()
                self.pages.health.set_report(values, datetime.now().astimezone().strftime('%d %b %Y %H:%M:%S'))
            except Exception:
                logging.exception('System health refresh failed')
                self.pages.health.set_report({'health': 'Unavailable; check application log'},
                                             datetime.now().astimezone().strftime('%d %b %Y %H:%M:%S'))
            self.health_future = None
        if self.health_future is None and monotonic() >= self.next_health:
            self.refresh_health()

    def submit(self, function, *args):
        if len(self.pending) >= 16:
            self.notice.emit('Command queue busy; retry after pending work completes.')
            return
        self.pending.append(self.runtime.sessions.worker.submit(function, *args))

    def action(self, event):
        self.notice.emit(event['severity'] + ': ' + event['name'])
        self.runtime.window.show_live_alert(event['name'])
        if 'sound' in event['actions']:
            from PySide6.QtWidgets import QApplication
            QApplication.beep()

    def live_overlays(self, state):
        self.runtime.labels = {p['track']: 'P'+p['track'].split(':')[-1].zfill(3) for p in state['people']}
        for name, camera in self.runtime.window.live.cameras.items():
            camera.visible = sum(p['track'].startswith(name+':') and p['tracking']=='Tracked' for p in state['people'])
            if self.runtime.cfg.get('_phase2'):
                records=[p for p in state['people'] if p['track'].startswith(name+':')]
                text = ('\n'.join(f"{self.runtime.labels[p['track']]} | RFID: {p['rfid']} | Dwell: {p['dwell']} s | {p['instruction']}" for p in records[:4]) or 'No active tracked persons')
                text += '\nRFID readers: ' + (', '.join(f'{rname} {status}' for rname, status in self.reader_status.items()) or 'Not configured')
                camera.workflow_diagnostic_text = text
                camera.diagnostic_text = text
                camera.info.hide()
            camera.repaint_views()

    def reload(self):
        if not self.ready: return
        from copy import deepcopy
        from ui.dashboard import _build_regions
        self.runtime.cfg['roi'] = deepcopy(self.runtime.window.cfg.get('roi', self.runtime.cfg['roi']))
        if hasattr(self.runtime.sessions, 'person_monitor'):
            self.runtime.sessions.person_monitor.cfg['roi'] = deepcopy(self.runtime.cfg['roi'])
        if self.runtime.cfg.get('_phase2') and monotonic()>=self.next_automatic and (self.automatic_future is None or self.automatic_future.done()):
            if self.automatic_future:
                try:self.automatic_future.result()
                except Exception:self.notice.emit('Automatic report failed; check storage and report settings.')
            from services.phase2_reports import automatic
            self.automatic_future=self.reports.submit(automatic,self.runtime.db)
            self.next_automatic=monotonic()+30
        self.submit(self.runtime.sessions.person_monitor.reload)
        regions = self.pages.store.configs('detection_regions')
        for name, camera in self.runtime.window.live.cameras.items():
            roi_cfg = self.runtime.cfg['roi'].get(name, {})
            combined = _build_regions(roi_cfg)
            reverse = bool(roi_cfg.get('reverse', False))
            for r in regions:
                if r['camera_id'] == name and r.get('points'):
                    combined.append(dict(kind=r['kind'], points=r['points'], reverse=reverse))
            camera.regions = combined
            camera.repaint_views()
        configs = {config['id']: config for config in self.pages.store.configs('rfid_readers')}
        for reader_id, adapter in list(self.adapters.items()):
            config = configs.get(reader_id)
            if config is None or not config.get('enabled', True) or adapter.config != config:
                adapter.close(); self.adapters.pop(reader_id, None)
                owner = self.reader_owners.pop(reader_id, None)
                if owner and config and config.get('enabled', True):
                    self._connect_reader(config, owner)
        if self.session_mode and uses_rfid(self.session_mode):
            for config in configs.values():
                if config.get('enabled', True) and config['id'] not in self.adapters:
                    self._connect_reader(config, 'session')
        self.pages.rfid.status.setText('\n'.join(f'{k}: {v}' for k,v in self.reader_status.items()) or 'No enabled RFID readers configured.')
        self.runtime.window.rfid_monitor.refresh_readers()

    def _connect_reader(self, config, owner):
        if config['type']=='simulator' and self.runtime.cfg.get('_phase2'):
            self.reader_status[config['id']] = 'Disabled: development adapter'
            return
        reader = ReaderWorker(config)
        reader.auto_inventory = owner == 'session'
        self.adapters[config['id']] = reader
        self.reader_owners[config['id']] = owner
        self.reader_status[config['id']] = 'Connecting'
        reader.start()

    def start_session(self, mode):
        self.ready = True
        self.session_mode = mode
        self.reload()
        if uses_rfid(mode):
            self.pages.rfid.config.setEnabled(False)
        if mode == RFID:
            self.runtime.window.rfid_session_view.configure(self.pages.store.configs('rfid_readers'))
        if uses_rfid(mode):
            for config in self.pages.store.configs('rfid_readers'):
                if not config.get('enabled', True): continue
                adapter = self.adapters.get(config['id'])
                if adapter is None:
                    self._connect_reader(config, 'session')
                else:
                    self.reader_owners[config['id']] = 'session'
                    adapter.auto_inventory = True
                    if adapter.status == 'Connected' and hasattr(adapter.adapter, 'start_inventory') and not getattr(adapter.adapter, 'inventory', False):
                        adapter.control('start')
        self.runtime.window.rfid_monitor.set_owned_readers(
            {reader for reader, owner in self.reader_owners.items() if owner == 'session'})

    def stop_session(self):
        self.session_mode = None
        self.pages.rfid.config.setEnabled(True)
        for reader_id, owner in list(self.reader_owners.items()):
            if owner == 'session':
                adapter = self.adapters.pop(reader_id)
                for _ in range(128):
                    item = adapter.poll()
                    if item is None: break
                    if item[0] == 'read':
                        self.submit(self.runtime.sessions.person_monitor.rfid, item[1], True)
                self.reports.submit(adapter.close)
                self.reader_owners.pop(reader_id, None)
                self.reader_status[reader_id] = 'Disconnected'
                self.runtime.window.rfid_monitor.on_status(reader_id, 'Disconnected')
                self.submit(self.runtime.sessions.person_monitor.reader_health,
                            reader_id, False, datetime.now().astimezone())
        self.runtime.window.rfid_monitor.set_owned_readers(set())

    def rfid_command(self, reader_id, action):
        adapter = self.adapters.get(reader_id)
        if self.reader_owners.get(reader_id) == 'session':
            self.notice.emit('Controlled by Monitoring Session. Stop Monitoring first.')
            return
        if action == 'connect':
            if not self.ready:
                self.runtime.sessions.initialize()
                self.ready = True
                self.reload()
            if adapter is None:
                config = next((c for c in self.pages.store.configs('rfid_readers') if c['id'] == reader_id and c.get('enabled', True)), None)
                if config: self._connect_reader(config, 'manual')
        elif adapter and action in ('start', 'stop', 'power'):
            adapter.control(action)
        elif adapter and action == 'disconnect':
            self.adapters.pop(reader_id, None)
            self.reader_owners.pop(reader_id, None)
            adapter.close()
            self.reader_status[reader_id] = 'Disconnected'
            self.submit(self.runtime.sessions.person_monitor.reader_health,reader_id,False,datetime.now().astimezone(),False)
            self.runtime.window.rfid_monitor.on_status(reader_id, 'Disconnected')
        elif adapter is None:
            self.notice.emit('Connect the reader before starting inventory.')

    def inject(self, reader, uid):
        adapter = self.adapters.get(reader)
        if adapter is None or not hasattr(adapter, 'inject'):
            self.notice.emit('Reader unavailable; configure a simulator or keyboard adapter.')
            return
        try: adapter.inject(uid)
        except Exception:
            self.notice.emit('Read could not be queued; check the reader and retry.')

    def poll(self):
        self._poll_health()
        if not self.ready and hasattr(self.runtime.sessions, 'person_monitor'):
            self.ready = True; self.reload()
        for future in list(self.pending):
            if future.done():
                self.pending.remove(future)
                try:
                    result = future.result()
                    if isinstance(result, str): self.notice.emit(result)
                except Exception:
                    self.notice.emit('Operation failed. Check configuration, permissions and audit records.')
        if not self.ready: return
        if self.session_mode == RFID and monotonic() >= self.next_rfid_tick:
            self.next_rfid_tick = monotonic() + 1
            self.submit(self.runtime.sessions.person_monitor.tick, datetime.now().astimezone())
            self.runtime.window.rfid_session_view.sync_presence(self.runtime.db)
        if self.summary_future and self.summary_future.done():
            try:
                state = self.summary_future.result()
                state['cameras'] = sum(s=='Live' for s in self.runtime.window.camera_states.values())
                state['readers'] = len(self.adapters)
                self.summary_ready.emit(state)
            except Exception:
                logging.exception('Individual monitoring summary failed')
                self.notice.emit('Individual status unavailable; check monitoring health.')
            self.summary_future = None
        if self.summary_future is None and monotonic() >= self.next_summary:
            self.next_summary = monotonic() + 1
            self.summary_future = self.runtime.sessions.worker.submit(self.runtime.sessions.person_monitor.summary, datetime.now().astimezone())
        for reader_id, adapter in self.adapters.items():
            for _ in range(8):
                if len(self.pending) >= 16: break
                item = adapter.poll()
                if not item: break
                kind, value = item
                if kind=='read':
                    self.runtime.window.rfid_monitor.on_read(value)
                    if self.session_mode == RFID:
                        self.runtime.window.rfid_session_view.on_read(value, self._zone_for(value))
                    self.submit(self.runtime.sessions.person_monitor.rfid,value,
                                self.reader_owners.get(reader_id) == 'session')
                elif kind=='status':
                    previous = self.reader_status.get(reader_id)
                    self.reader_status[reader_id] = value
                    if value == 'Connected' or (value != 'Connecting' and previous != value):
                        self.submit(self.runtime.sessions.person_monitor.reader_health,reader_id,value=='Connected',datetime.now().astimezone(),
                                    self.reader_owners.get(reader_id) == 'session')
                    self.pages.rfid.status.setText('\n'.join(f'{k}: {v}' for k,v in self.reader_status.items()))
                    self.runtime.window.rfid_monitor.on_status(reader_id,value)
                    if self.session_mode == RFID:
                        self.runtime.window.rfid_session_view.on_status(reader_id, value)
                    if value == 'Connected' and getattr(adapter.adapter, 'antenna_mask', None) is not None:
                        self.runtime.window.rfid_monitor.diagnostics.setText(
                            self.runtime.window.rfid_monitor.diagnostics.text() +
                            f'  |  Reader antenna mask: {adapter.adapter.antenna_mask}')
                elif kind=='inventory':
                    self.runtime.window.rfid_monitor.on_status(reader_id, 'Inventory running' if value else 'Inventory stopped')
                elif kind=='error':
                    host = adapter.config.get('ip', '')
                    safe_error = value.replace(host, '[redacted]') if host else value
                    self.runtime.window.rfid_monitor.last_error = safe_error
                    self.runtime.window.rfid_monitor.on_status(reader_id, 'Error: ' + safe_error)
                elif kind=='power':
                    self.runtime.window.rfid_monitor.diagnostics.setText(value)
                elif kind=='retry':
                    self.runtime.window.rfid_monitor.retries = value

    def _zone_for(self, read):
        config = self.adapters[read.reader_id].config
        return next((a.get('zone_id') for a in config.get('antennas', [])
                     if str(a.get('port')) == read.antenna), None) or config.get('zone_id', '')

    def associate(self, journey, uid, reason):
        self.submit(self.runtime.sessions.person_monitor.manual_association, journey, uid, reason, getpass.getuser())

    def merge(self, source, destination, reason):
        self.submit(self.runtime.sessions.person_monitor.merge_journeys, source, destination, reason, getpass.getuser())

    def resolve_exit(self, visit, event, reason):
        self.submit(self.runtime.sessions.person_monitor.resolve_exit, visit, event, reason, getpass.getuser())

    def _submit_camera_op(self, function, *args):
        self.pending = [f for f in self.pending if not f.done()]
        self.pending.append(self.camera_pool.submit(function, *args))

    def test_camera(self, name, config):
        def check():
            from cameras.video_source import VideoSource
            try:
                with VideoSource(config, allow_direct_url=True) as source:
                    frame = source.read()
                    if frame is None:
                        raise OSError()
                    message = f'{name}: connection successful; {frame.shape[1]} x {frame.shape[0]} frame received.'
                    self.test_finished.emit(name, True, message)
                    return message
            except Exception:
                message = f'{name}: connection test failed; check source and credentials.'
                self.test_finished.emit(name, False, message)
                return message
        self._submit_camera_op(check)

    def connect_camera(self, name, config):
        self.runtime.ensure_preview()
        self._submit_camera_op(self.runtime.cameras.reconnect, name, config, True)

    def disconnect_camera(self, name):
        self._submit_camera_op(self.runtime.cameras.disconnect, name)

    def report(self, kind, reference, path):
        if len(self.pending) < 16:
            self.pending.append(self.reports.submit(export, self.runtime.db, kind, reference, path))

    def _on_report_finished(self, path):
        self.notice.emit(f"Saved report: {path}")
        for page in [self.runtime.window.reports_page, *self.runtime.window.period_reports]:
            page.progress.setText(f'Saved report: {path}')
        if hasattr(self.runtime.window, 'refresh_sessions'):
            self.runtime.window.refresh_sessions()

    def _on_report_error(self, message):
        self.notice.emit(f'Report failed: {message}')
        for page in [self.runtime.window.reports_page, *self.runtime.window.period_reports]:
            page.progress.setText(f'Report failed: {message}')

    def phase2_report(self,kind,reference,path):
        from services.phase2_reports import export as phase2_export
        for page in [self.runtime.window.reports_page, *self.runtime.window.period_reports]:
            page.progress.setText(f'Generating {kind} report...')
        def _run():
            try:
                out = phase2_export(self.runtime.db, kind, reference, path)
            except Exception as exc:
                self.report_error.emit(str(exc))
                raise
            self.report_finished.emit(out)
            return out
        if len(self.pending)<16:
            self.pending.append(self.reports.submit(_run))

    def stop(self):
        self.timer.stop()
        for adapter in self.adapters.values(): adapter.close()
        self.camera_pool.shutdown(wait=True)
        self.health_pool.shutdown(wait=True)
        self.reports.shutdown(wait=True)
        for future in self.pending:
            try: future.result()
            except Exception: pass
