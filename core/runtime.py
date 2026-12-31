"""GUI-thread coordinator. Worker threads only publish observations and frames."""
from copy import deepcopy
from time import monotonic
import psutil
from PySide6.QtCore import QObject, QTimer, Slot, Qt
from cameras.camera_manager import CameraManager
from inference.inference_worker import InferenceWorker
from core.session_service import SessionService
from services.notification_service import NotificationService
from services.exports import ExportQueue
from services.enterprise_runtime import EnterpriseRuntime
from core.monitoring_modes import UNIFIED, uses_cameras, uses_rfid


class Runtime(QObject):
    def __init__(self, root, cfg, db, window):
        super().__init__(window)
        self.root = root
        self.cfg = deepcopy(cfg)
        self.started=False
        self.monitoring_mode=None
        self.session_camera_workers=set()
        self.closed=False
        self.db = db
        self.window = window
        self.cameras = CameraManager(self.cfg)
        self.cameras.status.connect(self.camera_status)
        self.notifications = NotificationService(window)
        self.sessions = SessionService(self.cfg, db)
        self.sessions.changed.connect(self.notifications.update)
        self.sessions.failed.connect(window.fault)
        self.exports = ExportQueue(db)
        # This slot only schedules work and must also run during application shutdown.
        self.sessions.finished.connect(self.exports.automatic, Qt.DirectConnection)
        self.exports.failed.connect(window.fault)
        self.exports.saved.connect(self.export_done)
        window.export_requested.connect(self.exports.requested)
        self.inference = self._new_inference()
        self.sampling = self.cfg["system"]["developer_mode"]
        self.sample_time = monotonic()
        self.last_inference = None
        self.displayed = 0
        if self.sampling:
            self.process = psutil.Process()
            psutil.cpu_percent()
            window.metrics.show()
        self.shown = {}
        self.roi_shown = {}
        self.regions_shown = {}
        self.camera_health = {}
        self.overlays = {}
        self.labels = {}
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.render)
        self.enterprise = EnterpriseRuntime(self)
        window.camera_page.preview_requested.connect(self.sync_preview)
        window.enterprise.regions.preview_requested.connect(self.sync_preview)
        window.settings_applied.connect(self.apply_settings)

    def _new_inference(self):
        worker = InferenceWorker(self.root, self.cfg, self.cameras, self.sessions)
        worker.model_status.connect(self.window.set_model)
        worker.overlays.connect(self.overlay)
        worker.failure.connect(self.window.fault)
        worker.performance.connect(self.measured)
        return worker

    def start(self):
        if self.closed:
            self.window.restart_requested.emit()
            return
        if self.started:
            return
        mode = self.window.mode_selector.currentText() or UNIFIED
        self.started = True
        self.monitoring_mode = mode
        self.window.start_button.setEnabled(False)
        self.window.stop_button.setEnabled(True)
        self.window.mode_selector.setEnabled(False)
        self.exports.resume()
        try:
            if self.cfg.get('_phase2'):
                self.sessions.start_monitoring(mode)
                self.enterprise.start_session(mode)
            if uses_cameras(mode):
                prior_workers=set(self.cameras.workers)
                if self.inference.stopping.is_set() or self.inference.isFinished():
                    self.inference = self._new_inference()
                if self.cfg.get('_phase2'):
                    from datetime import datetime
                    now = datetime.now().astimezone()
                    for name, st in list(self.window.camera_states.items()):
                        if st in ('Live', 'Connecting', 'Offline', 'Disabled', 'Ended', 'Disconnected'):
                            self.enterprise.submit(self.sessions.person_monitor.health, name, st, now)
                self.cameras.start()
                self.session_camera_workers=set(self.cameras.workers)-prior_workers
                self.inference.start()
                self.timer.start()
            else:
                self.window.rfid_session_view.reset()
        except Exception:
            if self.cfg.get('_phase2'):
                try:
                    self.enterprise.stop_session()
                    self.sessions.stop_monitoring()
                except Exception:
                    pass
            self.started = False
            self.monitoring_mode = None
            self.window.start_button.setEnabled(True)
            self.window.stop_button.setEnabled(False)
            self.window.mode_selector.setEnabled(True)
            raise

    def stop_monitoring(self):
        if self.closed or not self.started:
            return
        self.started = False
        mode = self.monitoring_mode
        self.monitoring_mode = None
        self.window.start_button.setEnabled(False)
        self.window.stop_button.setEnabled(False)
        self.timer.stop()
        self.overlays.clear()
        self.shown.clear()
        self.roi_shown.clear()
        self.regions_shown.clear()
        self.labels.clear()
        if uses_cameras(mode):
            self.inference.stop()
            self.cameras.stop_owned(self.session_camera_workers)
            self.session_camera_workers.clear()
            if not self.cameras.workers:
                self.cameras.stop()
            for name in self.cameras.cameras:
                if any(getattr(worker, 'name', None) == name for worker in self.cameras.workers):
                    continue
                self.window.clear_frame(name)
                if self.cameras.cameras[name].get('type') != 'disabled':
                    self.window.set_camera(name, 'Stopped', 'Monitoring stopped')
            if self.cameras.workers:
                self.ensure_preview()
        if self.cfg.get('_phase2'):
            self.enterprise.stop_session()
            self.sessions.stop_monitoring()
            from services.phase2_reports import automatic
            if self.enterprise.automatic_future is None or self.enterprise.automatic_future.done():
                self.enterprise.automatic_future = self.enterprise.reports.submit(automatic, self.db)
        self.window.start_button.setText('Start Monitoring')
        self.window.start_button.setEnabled(True)
        self.window.mode_selector.setEnabled(True)
        if self.cameras.workers:
            self.ensure_preview()
        if hasattr(self.window, 'refresh_sessions'):
            self.window.refresh_sessions()

    def ensure_preview(self):
        if not self.closed and not self.timer.isActive():
            self.timer.start()

    @Slot(str)
    def sync_preview(self, name):
        if not name or self.closed:
            return
        latest = self.cameras.latest(name)
        frame = latest[2] if latest is not None else None
        seq = latest[0] if latest is not None else None
        status_info = self.camera_health.get(name)
        cam_page = self.window.camera_page
        if name in cam_page.cameras and cam_page.current_camera() == name:
            if frame is not None:
                cam_page.set_frame(name, frame)
                self.roi_shown[name] = seq
            elif status_info:
                cam_page.cameras[name].editor.canvas.set_status(*status_info)
        regions = self.window.enterprise.regions
        if regions.camera.currentText() == name:
            if frame is not None:
                regions.canvas.set_frame(frame)
                self.regions_shown[name] = seq
            elif status_info:
                regions.set_camera_status(name, *status_info)

    @Slot(dict)
    def apply_settings(self, new_cfg):
        self.cfg.update(deepcopy(new_cfg))
        if not self.started:
            self.cameras.cameras = deepcopy(new_cfg.get("cameras", {}))
        else:
            self.cameras.cameras.update(deepcopy(new_cfg.get("cameras", {})))
        if hasattr(self.sessions, "cfg"):
            self.sessions.cfg["roi"] = deepcopy(new_cfg.get("roi", {}))
            self.sessions.cfg["cameras"] = deepcopy(new_cfg.get("cameras", {}))
        if hasattr(self.sessions, "person_monitor"):
            self.sessions.person_monitor.cfg["roi"] = deepcopy(new_cfg.get("roi", {}))
            self.sessions.person_monitor.cfg["cameras"] = deepcopy(new_cfg.get("cameras", {}))
        self.enterprise.reload()
        self.sync_preview(self.window.camera_page.current_camera() if self.window.camera_page.cameras else "")

    @Slot(str)
    def export_done(self, message):
        self.window.statusBar().showMessage(message, 8000)

    @Slot(str, list)
    def overlay(self, name, boxes):
        self.overlays[name] = boxes

    @Slot(str, str, str)
    def camera_status(self, name, status, details):
        if status == 'Live' and hasattr(self.sessions, 'person_monitor'):
            from datetime import datetime
            self.enterprise.submit(self.sessions.person_monitor.health, name, status, datetime.now().astimezone())
        if status != "Live":
            self.overlays.pop(name, None)
            self.shown.pop(name, None)
            self.roi_shown.pop(name, None)
            self.regions_shown.pop(name, None)
            if name in self.inference.lost:
                self.inference.lost[name].set()
            self.sessions.interrupt(name, status)
            self.window.clear_frame(name)
        ui_status = 'Offline' if status in ('Disconnected', 'Frozen') else status
        self.camera_health[name] = (status if status == 'Disconnected' else ui_status, details)
        self.window.set_camera(name, ui_status, details)
        if status == 'Disconnected':
            if name in self.window.camera_page.cameras:
                self.window.camera_page.cameras[name].editor.canvas.set_status('Disconnected', details)
            if hasattr(self.window.enterprise, 'regions'):
                self.window.enterprise.regions.set_camera_status(name, 'Disconnected', details)

    @Slot(float, float)
    def measured(self, fps, latency):
        self.last_inference = (monotonic(), fps, latency)

    def metrics(self):
        elapsed = monotonic() - self.sample_time
        if elapsed < 1:
            return
        sources = self.cameras.stats()
        cameras = "   ".join(f"{key.title()} {stats['fps']:.1f} fps" for key, stats in sources.items())
        queue = sum(source["queue"] for source in sources.values())
        dropped = sum(source["dropped"] for source in sources.values())
        measured = "AI idle"
        if self.last_inference and monotonic() - self.last_inference[0] < 3:
            _, fps, ms = self.last_inference
            measured = f"AI {fps:.1f} fps   {ms:.0f} ms"
        rss = self.process.memory_info().rss / (1024**2)
        self.window.metrics.setText(
            f"{cameras}    •    {measured}    •    UI {self.displayed / elapsed:.1f} fps    •    "
            f"CPU {psutil.cpu_percent():.0f}%    RAM {rss:.0f} MiB    •    Dropped {dropped}    Queue {queue}/{len(sources)}")
        self.sample_time = monotonic()
        self.displayed = 0

    def render(self):
        refreshed = False
        cam_page = self.window.camera_page
        active_roi_cam = cam_page.current_camera() if cam_page.cameras else None
        regions = self.window.enterprise.regions
        active_region_cam = regions.camera.currentText()
        live_only = hasattr(self.window, 'live') and hasattr(self.window, 'camera_page')
        for name in (set(self.cameras.cameras) | set(self.cameras.workers)):
            latest = self.cameras.latest(name)
            if latest is None:
                continue
            seq, _ts, frame = latest
            if self.shown.get(name) != seq:
                self.shown[name] = seq
                boxes = [(*b[:4], self.labels.get(b[4], b[4]), *b[5:]) for b in self.overlays.get(name, [])]
                if live_only:
                    if name in self.window.live.cameras:
                        self.window.live.set_frame(name, frame, boxes)
                else:
                    self.window.set_frame(name, frame, boxes)
                refreshed = True
            if name == active_roi_cam and cam_page.isVisible() and self.roi_shown.get(name) != seq:
                self.roi_shown[name] = seq
                cam_page.set_frame(name, frame)
                refreshed = True
            if name == active_region_cam and regions.isVisible() and self.regions_shown.get(name) != seq:
                self.regions_shown[name] = seq
                regions.canvas.set_frame(frame)
                refreshed = True
        if self.sampling:
            self.displayed += int(refreshed and self.window.stack.currentIndex() in (0, 1))
            self.metrics()

    def stop(self):
        if self.closed:return
        if self.started:
            self.stop_monitoring()
        self.closed=True
        self.started=False
        self.window.start_button.setEnabled(True)
        self.window.start_button.setText('Restart Monitoring')
        self.window.stop_button.setEnabled(False)
        self.timer.stop()
        self.enterprise.stop()
        self.inference.stop()
        self.cameras.shutdown()
        self.sessions.stop()
        self.exports.stop()
