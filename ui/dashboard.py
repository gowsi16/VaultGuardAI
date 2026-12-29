"""Live monitoring dashboard. Only the two viewports are touched by frame delivery."""
from PySide6.QtCore import Qt, Slot, QSize
from PySide6.QtWidgets import QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QSizePolicy, QVBoxLayout, QWidget, QTabWidget, QTableWidget, QTableWidgetItem
from core.workflow_steps import STEPS
from PySide6.QtGui import QColor, QIcon, QImageReader, QPixmap
from pathlib import Path

from ui.icons import icon
from ui.widgets.activity import Timeline, clock
from ui.widgets.captures import CapturePanel
from ui.widgets.live_camera import LiveCamera


def duration(seconds):
    minutes, sec = divmod(int(max(0, seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{sec:02}"


class Metric(QFrame):
    def __init__(self, title, symbol, color, background):
        super().__init__()
        self.setObjectName("card")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(11, 8, 8, 8)
        layout.setSpacing(10)
        image = QLabel()
        image.setAlignment(Qt.AlignCenter)
        image.setFixedSize(36, 36)
        image.setStyleSheet(f"background:{background}; border-radius:10px;")
        image.setPixmap(icon(symbol, color, 21).pixmap(21))
        layout.addWidget(image)
        text = QVBoxLayout()
        text.setSpacing(0)
        label = QLabel(title)
        label.setStyleSheet("color:#aec0d5; font-size:12px; font-weight:500;")
        self.value = QLabel("0")
        self.value.setStyleSheet("font-size:24px; font-weight:700; color:#e4edf8;")
        self.sub = QLabel()
        self.sub.setStyleSheet("font-size:11px; color:#94a3b8;")
        self.sub.hide()
        text.addWidget(label)
        text.addWidget(self.value)
        text.addWidget(self.sub)
        text.setAlignment(Qt.AlignVCenter)
        layout.addLayout(text, 1)


class Dashboard(QWidget):
    def __init__(self, cfg, open_evidence, directory, audit=None):
        super().__init__()
        self.evidence_directory = Path(directory).resolve()
        self.sid = None
        self.phase2 = cfg.get('_phase2',False)
        self.layout_main = QVBoxLayout(self)
        self.layout_main.setContentsMargins(0, 0, 0, 0)
        self.layout_main.setSpacing(11)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.metrics = [
            Metric("Persons Detected", "users", "#2164db", "#e7f0ff"),
            Metric("ID Cards Captured", "card", "#088267", "#dbf6ee"),
            Metric("Faces Captured", "face", "#7c50ce", "#f0eaff"),
            Metric("Persons Entered", "enter", "#2274cc", "#e6f2ff"),
            Metric("Currently Inside", "inside", "#bc7007", "#fff2d9"),
            Metric("Persons Exited", "exit", "#148172", "#ddf7f2"),
        ]
        if self.phase2:
            self.metrics = [Metric(title, glyph, '#60a5fa', '#18304b') for title,glyph in
                [('Live Outside','users'),('Live Inside','inside'),('Entry','enter'),('Exit','exit'),('Dwell Time','history')]]
            self.metrics[0].setToolTip("Distinct confirmed persons currently detected inside the configured Outside ROI (excluding vault inside).")
            self.metrics[1].setToolTip("Confirmed vault occupancy from crossings compared with Inside ROI observation.")
            self.metrics[2].setToolTip("Vault entry count during the current monitoring session.")
            self.metrics[3].setToolTip("Vault exit count during the current monitoring session.")
            self.metrics[4].setToolTip("Current vault dwell time for active occupancy (Unknown when entry time is unavailable).")
        for metric in self.metrics:
            top.addWidget(metric, 1)
        self.layout_main.addLayout(top, 9)
        views = QGridLayout()
        views.setSpacing(12)
        self.views = views
        self.cameras = {}
        self.empty_cameras = QFrame()
        self.empty_cameras.setObjectName("card")
        empty_layout = QVBoxLayout(self.empty_cameras)
        empty_label = QLabel("No connected cameras in preview grid.\nUse Start Monitoring or connect cameras in Configuration.")
        empty_label.setAlignment(Qt.AlignCenter)
        empty_label.setStyleSheet("color:#93a6bd; font-size:13px;")
        empty_layout.addWidget(empty_label)
        for index, (name, source) in enumerate(cfg.get('cameras', {'entrance': {}, 'vault': {}}).items()):
            title = source.get('name', name.replace('_', ' ').title())
            camera = LiveCamera(title, cfg["system"]["overlay"])
            camera.preview_size=tuple(source.get('preview_resolution',[1280,720]))
            self.cameras[name] = camera
            if self.phase2:
                camera.hide()
            else:
                camera.setProperty("connected", True)
                views.addWidget(camera, 0, index)
        if self.phase2:
            self._layout_cameras()
        self.layout_main.addLayout(views, 48)
        self._banner()
        row = QHBoxLayout()
        row.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(10)
        self._session_summary(left)
        self.captures = CapturePanel(open_evidence, directory, audit)
        self.timeline = Timeline(open_evidence)
        if self.phase2:
            self.tabs = QTabWidget()
            self.tabs.addTab(self.timeline, "Live Activity")
            self.entry_snaps = QListWidget()
            self.entry_snaps.itemClicked.connect(lambda item: open_evidence(item.data(Qt.UserRole)))
            self.entry_snaps.itemDoubleClicked.connect(lambda item: open_evidence(item.data(Qt.UserRole)))
            self.tabs.addTab(self.entry_snaps, "Entry & Exit Snaps")
            self.face_card_snaps = QListWidget()
            self.face_card_snaps.itemClicked.connect(lambda item: open_evidence(item.data(Qt.UserRole)))
            self.face_card_snaps.itemDoubleClicked.connect(lambda item: open_evidence(item.data(Qt.UserRole)))
            self.tabs.addTab(self.face_card_snaps, "Face & ID Card Snaps")
            left.addWidget(self.tabs, 1)
            row.addLayout(left, 1)
            right = QFrame(objectName="card")
            right_layout = QVBoxLayout(right)
            right_layout.addWidget(QLabel("Workflow status"))
            self.person_selector = QComboBox()
            self.person_selector.currentIndexChanged.connect(self._show_steps)
            right_layout.addWidget(self.person_selector)
            self.steps = QTableWidget(len(STEPS), 3)
            self.steps.setHorizontalHeaderLabels(["Step", "Status", "Completed"])
            self.steps.horizontalHeader().setStretchLastSection(True)
            self.steps.verticalHeader().hide()
            self.steps.setEditTriggers(QTableWidget.NoEditTriggers)
            right_layout.addWidget(self.steps)
            row.addWidget(right, 1)
        else:
            left.addWidget(self.timeline, 1)
            row.addLayout(left, 1)
            row.addWidget(self.captures, 1)
        self.layout_main.addLayout(row, 35)
        self.update_state({})

    def _layout_cameras(self):
        active = [camera for camera in self.cameras.values() if camera.property("connected")] if self.phase2 else list(self.cameras.values())
        while self.views.count():
            item = self.views.takeAt(0)
            if item.widget():
                item.widget().hide()
        for col in range(max(4, len(self.cameras))):
            self.views.setColumnStretch(col, 0)
        for row in range(max(4, len(self.cameras))):
            self.views.setRowStretch(row, 0)
        if not active:
            self.views.addWidget(self.empty_cameras, 0, 0)
            self.views.setColumnStretch(0, 1)
            self.views.setRowStretch(0, 1)
            self.empty_cameras.show()
            return
        self.empty_cameras.hide()
        columns = 1 if len(active) == 1 else 2 if len(active) <= 4 else 3
        rows = (len(active) + columns - 1) // columns
        for col in range(columns):
            self.views.setColumnStretch(col, 1)
        for r in range(rows):
            self.views.setRowStretch(r, 1)
        for index, camera in enumerate(active):
            self.views.addWidget(camera, index // columns, index % columns)
            camera.show()

    def _show_steps(self):
        if not hasattr(self, 'person_selector'):
            return
        person = self.person_selector.currentData()
        workflows = getattr(self, "_workflows", {})
        steps = workflows.get(person, [])
        for row, (key, name) in enumerate(STEPS):
            step = steps[row] if row < len(steps) else {"status": "Pending", "time": None}
            for column, value in enumerate((name, step["status"], clock(step.get("time")) if step.get("time") else "--")):
                item = QTableWidgetItem(value)
                if column == 1:
                    color = "#34d399" if value == "Done" else "#fbbf24" if value == "Unavailable" else "#9fb4cc"
                    item.setForeground(QColor(color))
                self.steps.setItem(row, column, item)

    def _show_evidence(self, records, entry_exit_snaps=None, face_card_snaps=None):
        if not hasattr(self, 'entry_snaps'):
            return
        ee_records = entry_exit_snaps if entry_exit_snaps is not None else [
            r for r in records if r.get('kind') in ('entry', 'exit', 'zone_entry', 'zone_exit')
        ]
        fc_signature = tuple((p.get('id'), p.get('status'), p.get('card_path'), p.get('face_path')) for p in (face_card_snaps or ()))
        ee_signature = tuple((r.get('path'), r.get('kind'), r.get('time')) for r in ee_records)
        rec_signature = tuple((r.get('path'), r.get('kind'), r.get('time')) for r in records)
        sig = (ee_signature, fc_signature, rec_signature)
        if sig == getattr(self, '_evidence_signature', None):
            return
        self._evidence_signature = sig
        self.entry_snaps.clear()
        self.face_card_snaps.clear()

        def add_thumb(target, label, rel_path):
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, rel_path)
            if rel_path:
                path = (self.evidence_directory / str(rel_path)).resolve()
                if self.evidence_directory in path.parents and path.is_file():
                    reader = QImageReader(str(path))
                    if reader.size().isValid():
                        reader.setScaledSize(reader.size().scaled(QSize(96, 64), Qt.KeepAspectRatio))
                    image = reader.read()
                    if not image.isNull():
                        item.setIcon(QIcon(QPixmap.fromImage(image)))
            target.addItem(item)

        for record in ee_records:
            kind = str(record.get('kind', '')).replace('_', ' ').title()
            label = f"{kind}  •  {record.get('journey_id') or '--'}  •  {clock(record.get('time'))}  •  {record.get('visit_id') or '--'}"
            add_thumb(self.entry_snaps, label, record.get('path'))
        if face_card_snaps:
            for person in face_card_snaps:
                jid = person.get('id') or '--'
                rel = person.get('face_path') or person.get('card_path') or person.get('person_path')
                face_t = clock(person.get('face_time')) if person.get('face_time') else 'Pending'
                card_t = clock(person.get('card_time')) if person.get('card_time') else 'Pending'
                label = f"{jid} ({person.get('status', 'PENDING')})  •  Face: {face_t}  •  ID Card: {card_t}"
                add_thumb(self.face_card_snaps, label, rel)
            for record in records:
                if record.get('kind') == 'card_candidate':
                    label = f"Card candidate - review | {record.get('journey_id') or '--'} | {clock(record.get('time'))}"
                    add_thumb(self.face_card_snaps, label, record.get('path'))
        else:
            for record in records:
                kind = record.get('kind')
                if kind in ('face', 'card', 'card_candidate'):
                    label = f"{kind.title()}  •  {record.get('journey_id') or '--'}  •  {clock(record.get('time'))}"
                    add_thumb(self.face_card_snaps, label, record.get('path'))

    def _banner(self):
        frame = QFrame()
        frame.setObjectName("instruction")
        frame.setStyleSheet("QFrame#instruction { background:#1f3550; "
                            "border:1px solid #365372; border-radius:10px; }")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(16, 9, 16, 9)
        layout.setSpacing(12)
        glyph = QLabel()
        glyph.setPixmap(icon("shield", "#2467d6", 24).pixmap(24))
        layout.addWidget(glyph)
        self.instruction = QLabel()
        self.instruction.setWordWrap(True)
        self.instruction.setTextFormat(Qt.PlainText)
        self.instruction.setStyleSheet("font-size:17px; color:#c9e0ff; font-weight:650;")
        self.instruction.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.instruction, 1)
        self.workflow = QLabel()
        self.workflow.setStyleSheet("background:#ffffff; color:#1d57b2; padding:5px 12px;"
                                    "border-radius:7px; font-size:11px; font-weight:700;")
        self.workflow.setTextFormat(Qt.PlainText)
        layout.addWidget(self.workflow, 0, Qt.AlignVCenter)
        self.layout_main.addWidget(frame, 7)

    def _session_summary(self, parent):
        frame = QFrame()
        frame.setObjectName("card")
        layout = QHBoxLayout(frame)
        layout.setSpacing(10)
        layout.setContentsMargins(14, 10, 10, 10)
        self.values = []
        for title in ("Session ID", "Start time", "Session duration", "Vault occupied"):
            item = QVBoxLayout()
            item.setSpacing(3)
            label = QLabel(title)
            label.setStyleSheet("color:#a8bdd4; font-size:12px;")
            value = QLabel()
            value.setStyleSheet("font-size:13px; font-weight:650; color:#dce8f8;")
            self.values.append(value)
            item.addWidget(label)
            item.addWidget(value)
            layout.addLayout(item, 3 if title == "Session ID" else 2)
        parent.addWidget(frame)

    def set_frame(self, name, frame, overlays):
        self.cameras[name].set_frame(frame, overlays)

    def set_camera(self, name, status, details=""):
        if name not in self.cameras:
            return
        camera = self.cameras[name]
        camera.set_status(status, details)
        camera.setProperty("connected", status in ("Live", "Connected"))
        self._layout_cameras()

    @Slot(dict)
    def update_state(self, state):
        session = state.get("session") or {}
        if session.get("id") != self.sid:
            self.captures.hide_images()
            self.sid = session.get("id")
        people = session.get("persons", [])
        entered, exited = session.get("entries", 0), session.get("exits", 0)
        if self.phase2:
            outside_status = state.get("outside_status", "Connecting" if state else "Pending")
            live_outside = state.get("live_outside")
            outside_val = str(live_outside) if (outside_status == "Live" and live_outside is not None) else str(outside_status)
            inside_confirmed = state.get("live_inside", 0)
            inside_obs = state.get("observed_inside")
            inside_status = state.get("inside_status", "Connecting" if state else "Pending")
            entry_unknown = bool(state.get("entry_time_unknown"))
            dwell_val = "Unknown" if entry_unknown else duration(state.get("occupied", 0))
            counts = (outside_val, inside_confirmed, entered, exited, dwell_val)
            for metric, n in zip(self.metrics, counts):
                metric.value.setText(str(n))
            branch_occ = state.get("branch_occupancy")
            outside_sub = "Outside ROI" + (f" • Last: {live_outside}" if outside_status == "Stale" and live_outside is not None else "")
            self.metrics[0].sub.setText(outside_sub)
            self.metrics[0].sub.show()
            branch_note = f"\nBranch-wide occupancy (separate): {branch_occ}" if branch_occ is not None else ""
            self.metrics[0].setToolTip(
                f"Distinct confirmed persons currently detected in the configured Outside ROI.\nStatus: {outside_status}{branch_note}"
            )
            if state.get("inside_discrepancy"):
                self.metrics[1].sub.setText(f"⚠ ROI {inside_obs} != Crossing {inside_confirmed}")
                self.metrics[1].sub.setStyleSheet("font-size:11px; color:#fbbf24; font-weight:600;")
                self.metrics[1].setToolTip(
                    f"Discrepancy warning: Crossing occupancy is {inside_confirmed}, Inside ROI observation is {inside_obs}."
                )
            else:
                obs_label = str(inside_obs) if inside_obs is not None else str(inside_status)
                self.metrics[1].sub.setText(f"Inside ROI: {obs_label}")
                self.metrics[1].sub.setStyleSheet("font-size:11px; color:#94a3b8;")
                self.metrics[1].setToolTip(
                    f"Confirmed vault occupancy: {inside_confirmed} | Observed in Inside ROI: {obs_label} ({inside_status})."
                )
            self.metrics[1].sub.show()
            combined = state.get("combined_session") or {}
            if combined:
                self.metrics[2].sub.setText(f"Combined: {combined.get('entries', 0)}")
                self.metrics[3].sub.setText(f"Combined: {combined.get('exits', 0)}")
                self.metrics[2].sub.show()
                self.metrics[3].sub.show()
            else:
                self.metrics[2].sub.setText("Current session")
                self.metrics[3].sub.setText("Current session")
                self.metrics[2].sub.show()
                self.metrics[3].sub.show()
            self.metrics[4].sub.setText("Entry time unknown" if entry_unknown else f"Session: {duration(state.get('duration', 0))}")
            self.metrics[4].sub.show()
        else:
            counts = (len(people), sum(bool(p["card_path"]) for p in people),
                      sum(bool(p["face_path"]) for p in people), entered, max(0, entered - exited), exited)
            for metric, n in zip(self.metrics, counts):
                metric.value.setText(str(n))
        stays = state.get("stays", {})
        durations = [f"V{track}    {duration(elapsed)}" for track, elapsed in stays.items()]
        uncertain = entered - exited - len(stays)
        if uncertain > 0:
            durations.append(f"Uncertain individual duration for {uncertain} occupants")
        if not self.phase2 or durations:
            self.metrics[4].setToolTip("\n".join(durations) if durations else "Active vault dwell time")
        for name, key in (("entrance", "visible"), ("vault", "vault_visible")):
            if name not in self.cameras:
                continue
            camera = self.cameras[name]
            if camera.visible != state.get(key, 0):
                camera.visible = state.get(key, 0)
                camera.repaint_views()
        self.instruction.setText(" ".join(state.get("instruction", "WAITING FOR PERSON").splitlines()))
        self.workflow.setText(state.get("workflow", "SYSTEM READY"))
        occupied_text = "Unknown" if state.get("entry_time_unknown") else duration(state.get("occupied", 0))
        for label, value in zip(self.values, (self.sid or "—", clock(session.get("start")),
                                             duration(state.get("duration", 0)),
                                             occupied_text)):
            label.setText(value)
        if people != self.captures.records:
            self.captures.populate(people)
        self._show_evidence(state.get('evidence_records', []),
                            state.get('entry_exit_snaps'),
                            state.get('face_card_snaps'))
        if hasattr(self, 'person_selector'):
            workflows = state.get("workflows", {})
            labels = state.get("workflow_labels", {})
            signature = (workflows, labels)
            if signature != getattr(self, "_workflow_signature", None):
                self._workflow_signature = signature
                self._workflows = workflows
                chosen = self.person_selector.currentData()
                self.person_selector.blockSignals(True)
                self.person_selector.clear()
                for person_id in workflows:
                    self.person_selector.addItem(labels.get(person_id, str(person_id)), person_id)
                index = self.person_selector.findData(chosen)
                if index >= 0:
                    self.person_selector.setCurrentIndex(index)
                self.person_selector.blockSignals(False)
            self._show_steps()
        if self.phase2:
            events = state.get('events', [])
            if self.sid or events:
                tl_id = self.sid or f"events-{events[0]['id']}"
                self.timeline.update_session(dict(id=tl_id, events=events, status='OBSERVED'))
            else:
                self.timeline.update_session({})
        else:
            self.timeline.update_session(session)
