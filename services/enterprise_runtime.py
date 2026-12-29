"""Bounded UI-to-worker commands; reader polling never waits on the GUI thread."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from time import monotonic
import getpass

from PySide6.QtCore import QObject, QTimer, Signal
from services.rfid import ReaderWorker
from services.enterprise_exports import export


class EnterpriseRuntime(QObject):
    notice = Signal(str)
    summary_ready = Signal(dict)
    test_finished = Signal(str, bool, str)
    report_finished = Signal(str)

    def __init__(self, runtime):
        super().__init__(runtime)
        self.runtime = runtime
        self.pages = runtime.window.enterprise
        self.pending = []
        self.adapters = {}
        self.reader_status = {}
        self.reports = ThreadPoolExecutor(1, thread_name_prefix='individual-reports')
        self.notice.connect(runtime.window.statusBar().showMessage)
        runtime.sessions.action_event.connect(self.action)
        self.timer = QTimer(self); self.timer.setInterval(250); self.timer.timeout.connect(self.poll)
        self.pages.rfid.injected.connect(self.inject)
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
        self.automatic_future=None
        self.next_automatic=0
        self.started_at=monotonic()
        self.timer.start()

    def submit(self, function, *args):
        if len(self.pending) >= 16:
            self.notice.emit('Command queue busy; retry after pending work completes.')
            return
        self.pending.append(self.runtime.sessions.worker.submit(function, *args))

    def action(self, event):
        self.notice.emit(event['severity'] + ': ' + event['name'])
        if 'sound' in event['actions']:
            from PySide6.QtWidgets import QApplication
            QApplication.beep()

    def live_overlays(self, state):
        self.runtime.labels = {p['track']: 'P'+p['track'].split(':')[-1].zfill(3) for p in state['people']}
        for name, camera in self.runtime.window.live.cameras.items():
            camera.visible = sum(p['track'].startswith(name+':') and p['tracking']=='Tracked' for p in state['people'])
            if self.runtime.cfg.get('_phase2'):
                records=[p for p in state['people'] if p['track'].startswith(name+':')]
                camera.diagnostic_text = '\n'.join(f"{self.runtime.labels[p['track']]} | RFID: {p['rfid']} | Dwell: {p['dwell']} s | {p['instruction']}" for p in records[:4]) or 'No active tracked persons'
                camera.info.hide()
            camera.repaint_views()

    def reload(self):
        if not self.ready: return
        from copy import deepcopy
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
            camera.regions = [r for r in regions if r['camera_id']==name]
            if not camera.regions:
                camera.regions = [dict(kind=k, points=v) for k,v in self.runtime.cfg['roi'].get(name, {}).items() if k not in ('reverse','ignored') and isinstance(v, list) and v]
            camera.repaint_views()
        for reader in self.adapters.values(): reader.close()
        self.adapters.clear()
        self.reader_status.clear()
        for config in self.pages.store.configs('rfid_readers'):
            if not config.get('enabled', True): continue
            if config['type']=='simulator' and self.runtime.cfg.get('_phase2'):
                self.reader_status[config['id']] = 'Disabled: development adapter'
                continue
            reader = ReaderWorker(config)
            reader.start()
            self.adapters[config['id']] = reader
            self.reader_status[config['id']] = 'Connecting'
        self.pages.rfid.status.setText('\n'.join(f'{k}: {v}' for k,v in self.reader_status.items()) or 'No enabled RFID readers configured.')

    def inject(self, reader, uid):
        adapter = self.adapters.get(reader)
        if adapter is None or not hasattr(adapter, 'inject'):
            self.notice.emit('Reader unavailable; configure a simulator or keyboard adapter.')
            return
        try: adapter.inject(uid)
        except Exception:
            self.notice.emit('Read could not be queued; check the reader and retry.')

    def poll(self):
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
        if self.summary_future and self.summary_future.done():
            try:
                state = self.summary_future.result()
                state['cameras'] = sum(s=='Live' for s in self.runtime.window.camera_states.values())
                state['readers'] = len(self.adapters)
                import psutil
                import shutil
                disk=shutil.disk_usage(self.runtime.db.directory)
                recorder=getattr(self.runtime.sessions,'recording',None)
                state['health'] = dict(cameras=self.runtime.cameras.stats(), connections=self.runtime.window.camera_states,
                                       models=self.runtime.window.model_states, readers=self.reader_status,
                                       cpu=psutil.cpu_percent(), memory_mib=round(psutil.Process().memory_info().rss/1048576, 1),
                                       command_queue=len(self.pending),uptime_seconds=round(monotonic()-self.started_at),
                                       ram_used_percent=psutil.virtual_memory().percent,
                                       storage_free_gib=round(disk.free/1073741824,2),storage_used_gib=round(disk.used/1073741824,2),
                                       inference=dict(self.runtime.inference.camera_metrics),
                                       inference_worker=self.runtime.inference.isRunning(),database='Available',
                                       recording_worker=recorder.thread.is_alive() if recorder else False,
                                       recording_queue=recorder.queue.qsize() if recorder else 0,
                                       recording_dropped=recorder.dropped if recorder else 0)
                self.pages.health.setPlainText(__import__('json').dumps(state['health'], indent=2))
                self.summary_ready.emit(state)
            except Exception:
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
                    self.submit(self.runtime.sessions.person_monitor.rfid,value)
                else:
                    self.reader_status[reader_id] = value
                    self.submit(self.runtime.sessions.person_monitor.reader_health,reader_id,value=='Connected',datetime.now().astimezone())
                    self.pages.rfid.status.setText('\n'.join(f'{k}: {v}' for k,v in self.reader_status.items()))

    def associate(self, journey, uid, reason):
        self.submit(self.runtime.sessions.person_monitor.manual_association, journey, uid, reason, getpass.getuser())

    def merge(self, source, destination, reason):
        self.submit(self.runtime.sessions.person_monitor.merge_journeys, source, destination, reason, getpass.getuser())

    def resolve_exit(self, visit, event, reason):
        self.submit(self.runtime.sessions.person_monitor.resolve_exit, visit, event, reason, getpass.getuser())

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
        if len(self.pending) < 16:
            self.pending.append(self.reports.submit(check))

    def connect_camera(self, name, config):
        self.runtime.ensure_preview()
        self.submit(self.runtime.cameras.reconnect, name, config, True)

    def disconnect_camera(self, name):
        self.submit(self.runtime.cameras.disconnect, name)

    def report(self, kind, reference, path):
        if len(self.pending) < 16:
            self.pending.append(self.reports.submit(export, self.runtime.db, kind, reference, path))

    def _on_report_finished(self, path):
        self.notice.emit(f"Saved report: {path}")
        if hasattr(self.runtime.window, 'refresh_sessions'):
            self.runtime.window.refresh_sessions()

    def phase2_report(self,kind,reference,path):
        from services.phase2_reports import export as phase2_export
        def _run():
            out = phase2_export(self.runtime.db, kind, reference, path)
            self.report_finished.emit(out)
            return out
        if len(self.pending)<16:
            self.pending.append(self.reports.submit(_run))

    def stop(self):
        self.timer.stop()
        for adapter in self.adapters.values(): adapter.close()
        self.reports.shutdown(wait=True)
        for future in self.pending:
            try: future.result()
            except Exception: pass
