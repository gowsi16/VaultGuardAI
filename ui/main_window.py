"""Application shell for local monitoring and audited operator actions."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QPushButton, QScrollArea, QStackedWidget, QTabWidget, QVBoxLayout, QWidget, QComboBox,
)

from config import save_config, validate_config
from ui.alerts_page import AlertsPage
from ui.camera_settings import CameraSettings
from ui.dashboard import Dashboard
from ui.history_page import HistoryPage, MonitoringHistoryPage
from ui.icons import icon
from ui.model_settings import ModelSettings
from ui.system_settings import SystemSettings
from ui.enterprise import EnterprisePages
from ui.rfid_monitor import RFIDMonitor
from ui.rfid_session import RFIDSessionView
from ui.evidence_browser import EvidenceBrowser
from core.monitoring_modes import MODES, RFID


NAV = (("live", "Live Monitoring"), ("camera", "Evidence"),
       ("history", "Reports"), ("settings", "Configuration"))


def label(text, style):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    item.setStyleSheet(style)
    return item


def symbol(name, size=20, color="#657792"):
    item = QLabel()
    item.setPixmap(icon(name, color, size).pixmap(size, size))
    return item


def about():
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(32, 32, 32, 32)
    card = QFrame(objectName="card")
    content = QVBoxLayout(card)
    content.setContentsMargins(32, 32, 32, 32)
    content.setSpacing(15)
    content.addWidget(symbol("shield", 58, "#2563eb"))
    content.addWidget(QLabel("VaultGuardAI", objectName="title"))
    content.addWidget(label("Vault Monitoring System", "font-size:18px"))
    for paragraph in (
        "Entrance monitoring records ID card and face images. Camera tracks are temporary "
        "and independent. The system compares counts and does not verify identity.",
        "Configure both sources under Camera Configuration, then draw the entrance, "
        "presentation and doorway zones. Check model availability in AI Model Settings.",
        "Use Session History to review the sequence of events, access evidence and export "
        "reports. Video tests have separate records. Processing and storage are local.",
    ):
        text = label(paragraph, "font-size:15px;color:#546782;")
        text.setWordWrap(True)
        content.addWidget(text)
    layout.addWidget(card)
    layout.addStretch()
    return page


class MainWindow(QMainWindow):
    export_requested = Signal(str, object, str)
    restart_requested = Signal()
    settings_applied = Signal(dict)

    def __init__(self, root, cfg, db):
        super().__init__()
        self.root, self.cfg, self.db = Path(root), cfg, db
        self.camera_states = {}
        self.model_states = {}
        self.system_fault = ""
        self.setWindowIcon(icon("shield", "#2563eb", 48))
        self.setWindowTitle("VaultGuardAI  •  Vault Monitoring System")
        self.resize(1540, 920)
        self.setStyleSheet((Path(__file__).parent / "styles/app.qss").read_text(encoding="utf-8"))
        shell = QWidget()
        self.setCentralWidget(shell)
        row = QHBoxLayout(shell)
        row.setSpacing(0)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._sidebar())
        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        row.addLayout(main, 1)
        main.addWidget(self._header())
        self.stack = QStackedWidget()
        self.stack.setContentsMargins(10, 8, 10, 8)
        main.addWidget(self.stack, 1)
        self.live = Dashboard(cfg, self.open_evidence, db.directory, db.audit)
        self.live_page = QWidget()
        live_layout = QVBoxLayout(self.live_page)
        live_layout.setContentsMargins(0, 0, 0, 0)
        controls = QHBoxLayout()
        self.mode_selector = QComboBox()
        self.mode_selector.addItems(MODES)
        self.mode_selector.setMinimumWidth(210)
        self.mode_selector.setToolTip('Choose which devices this monitoring session will own')
        controls.addWidget(self.mode_selector)
        controls.addWidget(self.start_button)
        controls.addWidget(self.stop_button)
        self.live_alert_button = QPushButton('Alerts: 0')
        self.live_alert_button.clicked.connect(self.open_alerts)
        controls.addWidget(self.live_alert_button)
        controls.addStretch()
        live_layout.addLayout(controls)
        self.live_stack = QStackedWidget()
        self.live_stack.addWidget(self.live)
        self.rfid_session_view = RFIDSessionView()
        self.live_stack.addWidget(self.rfid_session_view)
        live_layout.addWidget(self.live_stack, 1)
        self.mode_selector.currentTextChanged.connect(
            lambda mode: self.live_stack.setCurrentIndex(1 if mode == RFID else 0))
        self.history = HistoryPage(db, self.open_evidence, self.export_pdf, self.export_csv)
        self.alerts = AlertsPage(db)
        self.enterprise = EnterprisePages(self)
        self.rfid_monitor = RFIDMonitor(self.enterprise.store)
        self.camera_page = CameraSettings(cfg, self.save, store=self.enterprise.store)
        self.models = ModelSettings(cfg, self.save)
        self.system = SystemSettings(cfg, self.save)
        from ui.enterprise import AuditPage
        self.events_page = AuditPage(self.enterprise.store, 'tracking_events', self.open_evidence)
        self.evidence_page = AuditPage(self.enterprise.store, 'evidence_records', self.open_evidence)
        self.evidence_browser = EvidenceBrowser(db, self.open_evidence)
        self.evidence_browser.addTab(self.evidence_page, 'All Evidence Records')
        self.configuration = QTabWidget()
        self.general_settings = QTabWidget()
        for page, title in [(self.system, 'General'), (self.models, 'AI Models'),
                            (self.enterprise.employees, 'Employees'), (self.enterprise.people, 'Journeys')]:
            self.general_settings.addTab(page, title)
        self.rfid_setup = QTabWidget()
        self.rfid_setup.addTab(self.rfid_monitor, 'Reader Setup & Diagnostics')
        self.rfid_setup.addTab(self.enterprise.rfid, 'Tag Registration & Keyboard Input')
        self.recording_settings = QTabWidget()
        from ui.operational_settings import OperationalSettings
        for section,title in [('recording','Recording'),('storage','Storage'),('reports','Report Schedule')]:
            self.recording_settings.addTab(OperationalSettings(db,section),title)
        for page, title in [(self.general_settings,'General Settings'), (self.camera_page,'Camera Setup'),
                            (self.enterprise.zones,'Zone & ROI Setup'), (self.rfid_setup,'RFID Setup'),
                            (self.enterprise.rules,'SOP Rules'), (self.recording_settings,'Recording & Storage'),
                            (self.enterprise.health,'System Health')]:
            self.configuration.addTab(page,title)
        self.sessions_page = QTabWidget()
        self.monitoring_history = MonitoringHistoryPage(db, self.open_evidence, self.export_monitoring_pdf)
        self.sessions_page.addTab(self.monitoring_history, 'Session History')
        self.combined = AuditPage(self.enterprise.store, 'combined_sessions', self.open_evidence)
        self.sessions_page.addTab(self.combined, 'Combined sessions')
        self.sessions_page.addTab(self.enterprise.visits, 'Individual visits')
        self.sessions_page.addTab(self.history, 'Legacy sessions')
        self.sessions_page.setCurrentIndex(0)
        from ui.reports_page import ReportsPage
        self.reports_page=ReportsPage()
        self.alerts_tabs = QTabWidget()
        from ui.report_history import ReportHistory
        self.violations_history = ReportHistory(db, 'violations', self.open_evidence)
        self.event_history = ReportHistory(db, 'events', self.open_evidence)
        self.alerts_tabs.addTab(self.violations_history, 'Alert History')
        self.alerts_tabs.addTab(self.enterprise.alerts, 'SOP Violations')
        self.alerts_tabs.addTab(self.alerts, 'Legacy Alerts')
        self.events_tabs = QTabWidget()
        self.events_tabs.addTab(self.event_history, 'Event History')
        self.events_tabs.addTab(self.events_page, 'Monitoring Events')
        self.events_tabs.addTab(self.enterprise.audit, 'Audit & Rule Evaluations')
        self.reports_tabs = QTabWidget()
        self.reports_tabs.addTab(self.sessions_page, 'Session History')
        self.reports_tabs.addTab(self.alerts_tabs, 'Alerts & Violations')
        self.reports_tabs.addTab(self.events_tabs, 'Event History')
        from ui.reports_page import PeriodReportPage
        self.period_reports = []
        for kind, title in [('daily','Daily Reports'),('weekly','Weekly Reports'),('monthly','Monthly Reports')]:
            page = PeriodReportPage(kind)
            page.requested.connect(self.reports_page.requested)
            self.period_reports.append(page)
            self.reports_tabs.addTab(page, title)
        self.reports_tabs.addTab(self.reports_page, 'PDF Export')
        for page in (self.live_page,self.evidence_browser,self.reports_tabs,self.configuration):
            self.stack.addWidget(page)
        self.enterprise.employees.history_requested.connect(self.employee_history)
        self.navigate(0)
        self.metrics = label("", "background:#132b4e;color:#e3efff;padding:5px;font-size:12px;")
        self.metrics.hide()
        main.addWidget(self.metrics)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.tick()
        for name in cfg["cameras"]:
            self.set_camera(name, "Offline", "Waiting for camera")
        for name, model in cfg["models"].items():
            path = self.root / model["path"]
            self.set_model(name, ("Loading" if path.exists() else "Missing") if model["enabled"] else "Disabled")

    def _sidebar(self):
        panel = QFrame(objectName="sidebar")
        panel.setFixedWidth(222)
        side = QVBoxLayout(panel)
        side.setContentsMargins(12, 18, 12, 18)
        side.setSpacing(5)
        brand = QHBoxLayout()
        brand.addSpacing(6)
        brand.addWidget(symbol("shield", 36, "#60a5ff"))
        name = QVBoxLayout()
        name.setSpacing(0)
        name.addWidget(label("VaultGuardAI", "font-size:19px;font-weight:800;color:white;letter-spacing:1px;"))
        brand.addLayout(name, 1)
        side.addLayout(brand)
        self.buttons = []
        for i, (key, title) in enumerate(NAV):
            if i in (0, 3):
                side.addSpacing(18)
                side.addWidget(label("  " + ("OPERATIONS" if i == 0 else "CONFIGURATION"),
                                     "color:#8ca5c8;font-weight:600;font-size:10px;letter-spacing:1.5px;"))
                side.addSpacing(5)
            if i == 3:
                side.addStretch()
            btn = QPushButton(icon(key, "#c4d1e5"), "  " + title, objectName="nav")
            btn.setCheckable(True)
            btn.setIconSize(QSize(19, 19))
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda checked, index=i: self.navigate(index))
            side.addWidget(btn)
            self.buttons.append(btn)
        side.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(240)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(panel)
        return scroll

    def _header(self):
        frame = QFrame(objectName="header")
        row = QHBoxLayout(frame)
        row.setContentsMargins(22, 12, 22, 12)
        row.setSpacing(16)
        title = QVBoxLayout()
        title.setSpacing(1)
        title.addWidget(label("Vault Monitoring System", "font-size:20px;font-weight:700;"))
        info = self.cfg["system"]
        site = label("", "color:#b0c2da;font-size:12px;")
        site.setFixedWidth(250)
        site_text = info["branch"] + "   /   " + info["device_id"]
        site.setText(site.fontMetrics().elidedText(site_text, Qt.ElideRight, 245))
        site.setToolTip(site_text)
        title.addWidget(site)
        row.addLayout(title)
        row.addStretch()
        self.start_button=QPushButton('Start Monitoring')
        self.stop_button=QPushButton('Stop Monitoring');self.stop_button.setEnabled(False)
        if self.db.directory.name == "video-tests":
            row.addWidget(label("VIDEO TEST", "font-size:11px;color:#995600;font-weight:700;"))
        self.health = QLabel()
        row.addWidget(self.health, 0, Qt.AlignVCenter)
        self.clock = label("", "font-size:12px;font-weight:600;color:#b0c2da;")
        self.clock.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.clock)
        return frame

    def tick(self):
        self.clock.setText(datetime.now().strftime("%d %b %Y\n%H:%M:%S"))

    def employee_history(self, employee):
        self.enterprise.visits.search.setText(employee)
        self.sessions_page.setCurrentWidget(self.enterprise.visits)
        self.reports_tabs.setCurrentWidget(self.sessions_page)
        self.navigate(2)

    def open_alerts(self):
        self.reports_tabs.setCurrentWidget(self.alerts_tabs)
        self.navigate(2)
        if getattr(self, '_alert_legacy', False):
            self.alerts_tabs.setCurrentWidget(self.alerts)
            self.alerts.refresh()
            self.alerts.search.setText(getattr(self, '_alert_name', ''))
            return
        self.alerts_tabs.setCurrentWidget(self.violations_history)
        self.violations_history.refresh()
        name = getattr(self, '_alert_name', '')
        for row in range(self.violations_history.grid.rowCount()):
            cell = self.violations_history.grid.item(row, 5)
            if cell and cell.text() == name:
                self.violations_history.grid.selectRow(row)
                self.violations_history.detail()
                return
        if self.violations_history.grid.rowCount():
            self.violations_history.grid.selectRow(0)
            self.violations_history.detail()

    def show_live_alert(self, name, legacy=False):
        self._alert_name, self._alert_legacy = name, legacy
        self.live_alert_button.setText('Alerts: ' + str(getattr(self, '_alert_count', 0) + 1) + '  •  ' + name)
        self._alert_count = getattr(self, '_alert_count', 0) + 1
        self.live_alert_button.setStyleSheet('color:#fecaca;background:#4b1d29;border:1px solid #9f354b;')

    def navigate(self, index):
        if not 0 <= index < len(NAV):
            return
        self.stack.setCurrentIndex(index)
        if index == 1:
            self.evidence_browser.refresh_category(self.evidence_browser.tabText(self.evidence_browser.currentIndex()))
        for i, btn in enumerate(self.buttons):
            btn.setChecked(index == i)
            btn.setIcon(icon(NAV[i][0], "#ffffff" if index == i else "#c4d1e5"))

    def save(self, new_cfg):
        try:
            validate_config(new_cfg)
            removed = set(self.cfg.get('cameras', {})) - set(new_cfg.get('cameras', {}))
            if removed:
                self.enterprise.store.remove_cameras(removed)
            zone_assignments = {
                name: cam['zone_id']
                for name, cam in new_cfg.get('cameras', {}).items()
                if 'zone_id' in cam
            }
            if zone_assignments:
                enabled_map = {name: cam.get('type') != 'disabled' for name, cam in new_cfg['cameras'].items()}
                self.enterprise.store.assign_camera_zones(zone_assignments, enabled_map)
            save_config(self.root, deepcopy(new_cfg))
            if removed:
                from services.credentials import CredentialStore
                creds = CredentialStore()
                for cam in removed:
                    creds.delete(cam)
                    creds.delete(f"{cam}_substream")
            self.db.save_settings(new_cfg)
            self.db.audit("SETTINGS_SAVED")
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Cannot save settings", str(exc))
            return
        self.cfg.update(deepcopy(new_cfg))
        for name in removed:
            self.live.remove_camera(name)
            self.camera_states.pop(name, None)
        self.live.sync_cameras(self.cfg)
        self.enterprise.regions.sync_cameras(self.cfg)
        self.settings_applied.emit(deepcopy(self.cfg))
        if removed:
            self.update_health()
        for page in self.enterprise.config_pages:
            page.refresh()
        self.enterprise.regions.changed.emit()
        if QMessageBox.question(self, "Settings saved",
                                "Apply settings by restarting monitoring now? An interruption during "
                                "a session will be recorded for review.") == QMessageBox.Yes:
            self.restart_requested.emit()

    def open_evidence(self, relative):
        if not relative:
            return
        path = (self.db.directory / relative).resolve()
        if not path.is_relative_to(self.db.directory / "sessions") or path.suffix.lower() not in ('.jpg', '.avi'):
            return
        self.db.audit("EVIDENCE_VIEW", str(relative))
        if path.suffix.lower() == '.avi':
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            return
        image = QPixmap(str(path))
        if image.isNull():
            QMessageBox.information(self, "Evidence", "Image unavailable.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Evidence   /   " + path.name)
        view = QLabel()
        max_size = self.screen().availableGeometry().size() * 0.8
        view.setPixmap(image.scaled(max_size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        QVBoxLayout(dialog).addWidget(view)
        dialog.exec()
        dialog.deleteLater()

    def export_pdf(self, sid):
        self._export("pdf", sid, sid)

    def export_monitoring_pdf(self, sid):
        path, _ = QFileDialog.getSaveFileName(self, "Export Monitoring Session PDF",
                                              f"{sid}.pdf", "PDF (*.pdf)")
        if path:
            self.reports_page.requested.emit("monitoring", sid, path)

    def refresh_sessions(self):
        self.monitoring_history.refresh()
        self.combined.refresh()
        self.enterprise.visits.refresh()
        self.history.refresh()

    def export_csv(self, rows):
        self._export("csv", rows, "session-history")

    def _export(self, kind, data, name):
        path, _ = QFileDialog.getSaveFileName(self, "Export " + kind.upper(),
                                               name + "." + kind, f"{kind.upper()} (*.{kind})")
        if path:
            self.db.audit("EXPORT_" + kind.upper(), name)
            self.export_requested.emit(kind, data, path)

    def set_camera(self, name, status, details):
        if name in self.cfg.get('cameras', {}):
            self.camera_states[name] = status
        else:
            self.camera_states.pop(name, None)
        if name in self.live.cameras:
            self.live.set_camera(name, status, details)
        if name in self.camera_page.cameras:
            self.camera_page.set_camera(name, status, details)
        if hasattr(self, 'enterprise') and hasattr(self.enterprise, 'regions'):
            self.enterprise.regions.set_camera_status(name, status, details)
        self.update_health()

    def set_model(self, name, status):
        self.model_states[name] = status
        self.models.set_status(name, status)
        self.update_health()

    def update_health(self):
        problems = [name.replace("_", " ").title() + " model • " + status
                    for name, status in self.model_states.items()
                    if status not in ("Loaded", "OpenCV candidates") and (name != "door" or status != "Disabled")]
        if self.system_fault:
            problems.append(self.system_fault)
        for name, state in self.camera_states.items():
            if state != "Live":
                problems.append(f"{name.replace('_', ' ').title()} camera: {state}")
        display = "System healthy"
        if problems:
            display = "MODEL MISSING" if "Missing" in self.model_states.values() else "Check system"
        if self.system_fault:
            display = "System alert"
        self.health.setText(display)
        self.health.setToolTip("\n".join(problems))
        bg, fg = ("#4a3217", "#ffd38b") if problems else ("#173d34", "#9ce6bd")
        self.health.setStyleSheet(f"background:{bg};color:{fg};padding:6px 9px;border-radius:6px;"
                                  "font-weight:600;font-size:11px;")

    def fault(self, message):
        self.system_fault = message
        self.update_health()
        self.statusBar().showMessage(message)

    def clear_frame(self, name):
        self.camera_page.set_frame(name, None)
        if hasattr(self, 'enterprise') and hasattr(self.enterprise, 'regions') and self.enterprise.regions.camera.currentText() == name:
            self.enterprise.regions.canvas.set_frame(None)

    def set_frame(self, name, frame, overlays):
        if self.camera_page.isVisible():
            self.camera_page.set_frame(name, frame)
        if hasattr(self, 'enterprise') and hasattr(self.enterprise, 'regions') and self.enterprise.regions.isVisible() and self.enterprise.regions.camera.currentText() == name:
            self.enterprise.regions.canvas.set_frame(frame)
        if name in self.live.cameras:
            self.live.set_frame(name, frame, overlays)
