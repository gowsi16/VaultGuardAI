"""Live monitoring dashboard. Only the two viewports are touched by frame delivery."""
from PySide6.QtCore import Qt, Slot, QSize
from PySide6.QtWidgets import QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QSizePolicy, QSplitter, QVBoxLayout, QWidget, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView
from core.workflow_steps import STEPS
from PySide6.QtGui import QColor, QIcon, QImageReader, QPixmap
from pathlib import Path
from datetime import datetime

from ui.icons import icon
from ui.widgets.activity import Timeline, clock
from ui.widgets.captures import CapturePanel
from ui.widgets.live_camera import LiveCamera


def _build_regions(roi):
    roi = roi or {}
    regions = []
    reverse = bool(roi.get('reverse', False))
    for kind, pts in roi.items():
        if kind == 'reverse' or not isinstance(pts, list):
            continue
        if kind == 'ignored':
            for poly in pts:
                if poly:
                    regions.append({'kind': 'ignored', 'points': poly})
        elif pts:
            regions.append({'kind': kind, 'points': pts, 'reverse': reverse})
    return regions


def duration(seconds):
    minutes, sec = divmod(int(max(0, seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{sec:02}"


def preview_columns(count):
    return 1 if count <= 1 else 2 if count == 2 or count == 4 else 3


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
        self.text_layout = text
        text.setAlignment(Qt.AlignVCenter)
        layout.addLayout(text, 1)


class Dashboard(QWidget):
    def __init__(self, cfg, open_evidence, directory, audit=None):
        super().__init__()
        self.evidence_directory = Path(directory).resolve()
        self.open_evidence = open_evidence
        self.sid = None
        self.phase2 = cfg.get('_phase2', False)
        self._active_columns = None
        self.layout_main = QVBoxLayout(self)
        self.layout_main.setContentsMargins(0, 0, 0, 0)
        self.layout_main.setSpacing(6)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.metrics = [
            Metric("Persons Detected", "users", "#60a5fa", "#18304b"),
            Metric("ID Cards Captured", "card", "#9ce6bd", "#173d34"),
            Metric("Faces Captured", "face", "#e1bcff", "#3e2553"),
            Metric("Persons Entered", "enter", "#60a5fa", "#18304b"),
            Metric("Currently Inside", "inside", "#ffd38b", "#4a3217"),
            Metric("Persons Exited", "exit", "#9ce6bd", "#173d34"),
        ]
        if self.phase2:
            self.metrics = [Metric(title, glyph, '#60a5fa', '#18304b') for title, glyph in
                [('Live Outside', 'users'), ('Live Inside', 'inside'), ('Entry', 'enter'), ('Exit', 'exit')]]
            self.metrics[0].setToolTip("Distinct confirmed persons currently detected inside the configured Outside ROI (excluding vault inside).")
            self.metrics[1].setToolTip("Confirmed vault occupancy from crossings compared with Inside ROI observation.")
            self.metrics[2].setToolTip("Vault entry count during the current monitoring session.")
            self.metrics[3].setToolTip("Vault exit count during the current monitoring session.")
        for metric in self.metrics:
            top.addWidget(metric, 1)
        top_bar = QWidget()
        top_bar.setLayout(top)
        top_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.layout_main.addWidget(top_bar, 0)

        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(8)
        self.splitter.setStyleSheet(
            "QSplitter::handle:vertical { background:#1e334e; border-radius:3px; margin:2px 80px; }"
            "QSplitter::handle:vertical:hover { background:#38bdf8; }"
        )

        camera_pane = QWidget()
        camera_pane.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        camera_pane.setMinimumHeight(140)
        views = QGridLayout(camera_pane)
        views.setContentsMargins(0, 0, 0, 0)
        views.setSpacing(8)
        self.views = views
        self.cameras = {}
        self.empty_cameras = QFrame()
        self.empty_cameras.setObjectName("card")
        empty_layout = QVBoxLayout(self.empty_cameras)
        empty_label = QLabel("No active cameras")
        empty_label.setAlignment(Qt.AlignCenter)
        empty_label.setStyleSheet("color:#93a6bd; font-size:13px;")
        empty_layout.addWidget(empty_label)
        rois = cfg.get('roi', {})
        for index, (name, source) in enumerate(cfg.get('cameras', {'entrance': {}, 'vault': {}}).items()):
            title = source.get('name', name.replace('_', ' ').title())
            camera = LiveCamera(title, cfg["system"]["overlay"])
            camera.regions = _build_regions(rois.get(name, {}))
            self.cameras[name] = camera
            if self.phase2:
                camera.hide()
            else:
                camera.setProperty("connected", True)
                views.addWidget(camera, 0, index)
        if self.phase2:
            self._layout_cameras()
            self.outside_filter = QComboBox()
            self.outside_filter.addItem('All Outside Areas', None)
            for name, source in cfg['cameras'].items():
                area = source.get('zone_id') or name
                if area == 'vault' or self.outside_filter.findData(area) >= 0:
                    continue
                self.outside_filter.addItem(area.replace('_', ' ').title(), area)
            self.outside_filter.currentIndexChanged.connect(self._update_filtered_counts)
            self.outside_filter.setToolTip('Filter Live Outside by monitored area')
            self.metrics[0].text_layout.addWidget(self.outside_filter)
        self.splitter.addWidget(camera_pane)

        lower_pane = QWidget()
        lower_pane.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        # The lower pane contains a banner, summary, tab bar and workflow
        # selector before either view can scroll.  250 px keeps those controls
        # visible at 768 px-high windows; the views absorb any remaining rows.
        lower_pane.setMinimumHeight(250)
        lower_layout = QVBoxLayout(lower_pane)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        lower_layout.setSpacing(8)
        self._banner(lower_layout)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        left = QVBoxLayout()
        left.setSpacing(8)
        self._session_summary(left)
        self.captures = CapturePanel(open_evidence, directory, audit)
        self.timeline = Timeline(open_evidence)
        if self.phase2:
            self.tabs = QTabWidget()
            self.tabs.setMinimumHeight(128)
            self.tabs.addTab(self.timeline, "Live Activity")
            self.entry_snaps = QTableWidget(0, 7)
            self.entry_snaps.setHorizontalHeaderLabels(['Visit ID', 'Person ID', 'Entry date and time',
                                                         'Exit date and time', 'Dwell time', 'Entry snapshot', 'Exit snapshot'])
            self.entry_snaps.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.entry_snaps.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.entry_snaps.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
            self.entry_snaps.horizontalHeader().setStretchLastSection(True)
            self.entry_snaps.verticalHeader().hide()
            self.entry_snaps.setEditTriggers(QTableWidget.NoEditTriggers)
            self.entry_snaps.itemClicked.connect(lambda item: open_evidence(item.data(Qt.UserRole)) if item.data(Qt.UserRole) else None)
            self.tabs.addTab(self.entry_snaps, "Entry & Exit Snaps")
            self.face_card_snaps = QListWidget()
            self.face_card_snaps.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.face_card_snaps.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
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
            self.steps.setMinimumHeight(110)
            self.steps.setHorizontalHeaderLabels(["Step", "Status", "Completed time"])
            self.steps.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.steps.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            workflow_header = self.steps.horizontalHeader()
            workflow_header.setSectionResizeMode(0, QHeaderView.Stretch)
            workflow_header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
            workflow_header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
            workflow_header.setMinimumSectionSize(88)
            self.steps.verticalHeader().hide()
            self.steps.setEditTriggers(QTableWidget.NoEditTriggers)
            right_layout.addWidget(self.steps)
            row.addWidget(right, 1)
        else:
            left.addWidget(self.timeline, 1)
            row.addLayout(left, 1)
            row.addWidget(self.captures, 1)
        lower_layout.addLayout(row, 1)
        self.splitter.addWidget(lower_pane)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([420, 300])
        self.layout_main.addWidget(self.splitter, 1)
        self.update_state({})

    def _columns_for_active(self, count):
        if count == 3 and self.isVisible() and 0 < self.width() < 1260:
            return 2
        return preview_columns(count)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        active_count = len([c for c in self.cameras.values() if c.property('connected')]
                           if self.phase2 else self.cameras)
        if active_count == 3:
            target = self._columns_for_active(3)
            if target != self._active_columns:
                self._layout_cameras()

    def showEvent(self, event):
        super().showEvent(event)
        self._layout_cameras()

    def sync_cameras(self, new_cfg):
        cam_cfgs = new_cfg.get('cameras', {})
        rois = new_cfg.get('roi', {})
        for name in list(self.cameras):
            if name not in cam_cfgs:
                self.remove_camera(name)
        for name, source in cam_cfgs.items():
            if name not in self.cameras:
                title = source.get('name', name.replace('_', ' ').title())
                camera = LiveCamera(title, new_cfg.get('system', {}).get('overlay', True))
                camera.regions = _build_regions(rois.get(name, {}))
                self.cameras[name] = camera
                if self.phase2:
                    camera.hide()
                else:
                    camera.setProperty("connected", True)
            else:
                camera = self.cameras[name]
                camera.regions = _build_regions(rois.get(name, {}))
                camera.overlay.setChecked(bool(new_cfg.get('system', {}).get('overlay', True)))
                camera.repaint_views()
            if self.phase2 and hasattr(self, 'outside_filter'):
                area = source.get('zone_id') or name
                if area != 'vault' and source.get('count_category') != 'exclude' and self.outside_filter.findData(area) < 0:
                    self.outside_filter.addItem(area.replace('_', ' ').title(), area)
        self._layout_cameras()

    def _layout_cameras(self):
        active = ([camera for camera in self.cameras.values() if camera.property('connected')]
                  if self.phase2 else list(self.cameras.values()))
        while self.views.count():
            item = self.views.takeAt(0)
            if item.widget():
                item.widget().hide()
        for col in range(max(4, len(self.cameras))):
            self.views.setColumnStretch(col, 0)
        for row in range(max(4, len(self.cameras))):
            self.views.setRowStretch(row, 0)
        if not active:
            self._active_columns = 1
            self.views.addWidget(self.empty_cameras, 0, 0)
            self.views.setColumnStretch(0, 1)
            self.views.setRowStretch(0, 1)
            self.empty_cameras.show()
            return
        self.empty_cameras.hide()
        columns = self._columns_for_active(len(active))
        self._active_columns = columns
        rows = (len(active) + columns - 1) // columns
        for col in range(columns):
            self.views.setColumnStretch(col, 1)
        for r in range(rows):
            self.views.setRowStretch(r, 1)
        for index, camera in enumerate(active):
            if len(active) == 3 and columns == 2 and index == 2:
                self.views.addWidget(camera, 1, 0, 1, 2)
            else:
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
                item.setToolTip(value)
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

    def _show_visits(self, visits):
        signature = tuple((v.get('visit_id'), v.get('entry'), v.get('exit'), v.get('dwell'),
                           v.get('entry_path'), v.get('exit_path')) for v in visits)
        if signature == getattr(self, '_visit_signature', None):
            return
        self._visit_signature = signature
        self.entry_snaps.setRowCount(len(visits))
        for row, visit in enumerate(visits):
            def date(value):
                return datetime.fromisoformat(value).astimezone().strftime('%d %b %Y %H:%M:%S') if value else '—'

            values = (visit.get('visit_id') or '—', visit.get('person_id') or '—',
                      date(visit.get('entry')),
                      date(visit.get('exit')) if visit.get('exit') else visit.get('state', 'Incomplete'),
                      visit.get('dwell') or 'Incomplete')
            for column, value in enumerate(values):
                self.entry_snaps.setItem(row, column, QTableWidgetItem(value))
            for column, kind in ((5, 'entry'), (6, 'exit')):
                rel = visit.get(kind + '_path')
                item = QTableWidgetItem('View snapshot' if rel else 'No snapshot')
                item.setData(Qt.UserRole, rel)
                if rel:
                    path = (self.evidence_directory / str(rel)).resolve()
                    if self.evidence_directory in path.parents and path.is_file():
                        reader = QImageReader(str(path))
                        reader.setScaledSize(QSize(64, 44))
                        image = reader.read()
                        if not image.isNull():
                            item.setIcon(QIcon(QPixmap.fromImage(image)))
                self.entry_snaps.setItem(row, column, item)

    def _banner(self, parent_layout=None):
        frame = QFrame()
        frame.setObjectName("instruction")
        frame.setStyleSheet("QFrame#instruction { background:#1f3550; "
                            "border:1px solid #365372; border-radius:10px; }")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(14, 7, 14, 7)
        layout.setSpacing(12)
        glyph = QLabel()
        glyph.setPixmap(icon("shield", "#2467d6", 24).pixmap(24))
        layout.addWidget(glyph)
        self.instruction = QLabel()
        self.instruction.setWordWrap(True)
        self.instruction.setTextFormat(Qt.PlainText)
        self.instruction.setStyleSheet("font-size:16px; color:#c9e0ff; font-weight:650;")
        self.instruction.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.instruction, 1)
        self.workflow = QLabel()
        self.workflow.setStyleSheet("background:#1c385d; color:#c9e0ff; padding:5px 12px;"
                                    "border-radius:7px; font-size:11px; font-weight:700;")
        self.workflow.setTextFormat(Qt.PlainText)
        layout.addWidget(self.workflow, 0, Qt.AlignVCenter)
        (parent_layout if parent_layout is not None else self.layout_main).addWidget(frame)

    def _session_summary(self, parent):
        frame = QFrame()
        frame.setObjectName("card")
        layout = QHBoxLayout(frame)
        layout.setSpacing(10)
        layout.setContentsMargins(14, 10, 10, 10)
        self.values = []
        titles = ("Session ID", "Start time", "Session duration") if self.phase2 else ("Session ID", "Start time", "Session duration", "Vault occupied")
        for title in titles:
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
        if name in self.cameras:
            self.cameras[name].set_frame(frame, overlays)

    def set_camera(self, name, status, details=""):
        if name not in self.cameras:
            return
        camera = self.cameras[name]
        camera.set_status(status, details)
        camera.setProperty("connected", status == "Live")
        if self.phase2 and status != 'Live' and name in getattr(self, '_camera_counts', {}):
            self._camera_counts[name] = dict(self._camera_counts[name], count=0, status='Unavailable')
            self._update_filtered_counts()
        self._layout_cameras()

    def remove_camera(self, name):
        camera = self.cameras.pop(name, None)
        if camera is not None:
            if self.phase2:
                getattr(self, '_camera_counts', {}).pop(name, None)
                self._update_filtered_counts()
            self._layout_cameras()
            camera.deleteLater()

    def _update_filtered_counts(self):
        from core.live_counts import aggregate
        rows = getattr(self, '_camera_counts', {})
        outside_area = self.outside_filter.currentData()
        totals = aggregate(rows)
        if outside_area:
            outside_rows = {name: row for name, row in rows.items() if row.get('area') == outside_area}
            totals['outside'] = aggregate(outside_rows)['outside']
        for metric, kind in zip(self.metrics[:2], ('outside', 'inside')):
            item = totals[kind]
            value = item['count']
            metric.value.setText(str(value))
            note = 'Camera detections; unique count uncertain' if item['unique_uncertain'] else 'ROI persons'
            metric.sub.setText(f"{note} | Partial camera coverage" if item['partial'] else note)
            metric.sub.show()

    @Slot(dict)
    def update_state(self, state):
        session = state.get("session") or {}
        if session.get("id") != self.sid:
            self.captures.hide_images()
            self.sid = session.get("id")
        people = session.get("persons", [])
        entered, exited = session.get("entries", 0), session.get("exits", 0)
        if self.phase2:
            self._camera_counts = state.get('camera_counts', {})
            for row in self._camera_counts.values():
                area = row.get('area')
                if row.get('category') == 'outside' and area and self.outside_filter.findData(area) < 0:
                    self.outside_filter.addItem(area.replace('_', ' ').title(), area)
            counts = (0, 0, entered, exited)
            for metric, n in zip(self.metrics, counts):
                metric.value.setText(str(n))
            self.metrics[0].setToolTip('Current detections in monitored outside areas. See camera panels for connection status.')
            self.metrics[1].setToolTip('Current detections in Vault Room. A disconnected camera cannot confirm an empty vault.')
            self._update_filtered_counts()
            for name, row in self._camera_counts.items():
                if name in self.cameras:
                    camera = self.cameras[name]
                    camera.visible = row['count'] if row['status'] == 'Live' else 0
                    camera.roi_diagnostic_text = f"{row['name']}: {row['count']} ROI persons" if row['status'] == 'Live' else f"{row['name']}: {row['status']}"
                    camera.repaint_views()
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
        if not self.phase2:
            self.metrics[4].setToolTip("\n".join(durations) if durations else "Active vault dwell time")
        for name, key in (() if self.phase2 else (("entrance", "visible"), ("vault", "vault_visible"))):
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
                                             occupied_text)[:len(self.values)]):
            label.setText(value)
        if people != self.captures.records:
            self.captures.populate(people)
        self._show_evidence(state.get('evidence_records', []),
                            state.get('entry_exit_snaps'),
                            state.get('face_card_snaps'))
        if self.phase2:
            self._show_visits(state.get('visit_details', []))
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
