"""Live monitoring dashboard. Only the two viewports are touched by frame delivery."""
from PySide6.QtCore import Qt, Slot, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget, QPushButton, QInputDialog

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
        text.addWidget(label)
        text.addWidget(self.value)
        text.setAlignment(Qt.AlignVCenter)
        layout.addLayout(text, 1)


class Dashboard(QWidget):
    correction_requested=Signal(str,int,str)
    def __init__(self, cfg, open_evidence, directory, audit=None):
        super().__init__()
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
        for metric in self.metrics:
            top.addWidget(metric, 1)
        self.layout_main.addLayout(top, 9)
        if self.phase2:
            correct=QPushButton('Initialize / reconcile occupancy')
            correct.clicked.connect(self.correct)
            self.layout_main.addWidget(correct)
        views = QGridLayout()
        views.setSpacing(12)
        self.cameras = {}
        for index, (name, source) in enumerate(cfg.get('cameras', {'entrance': {}, 'vault': {}}).items()):
            title = source.get('name', name.replace('_', ' ').title())
            camera = LiveCamera(title, cfg["system"]["overlay"])
            camera.preview_size=tuple(source.get('preview_resolution',[1280,720]))
            self.cameras[name] = camera
            views.addWidget(camera, index // 3, index % 3)
        self.layout_main.addLayout(views, 48)
        self._banner()
        row = QHBoxLayout()
        row.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(10)
        self._session_summary(left)
        self.captures = CapturePanel(open_evidence, directory, audit)
        left.addWidget(self.captures, 1)
        row.addLayout(left, 1)
        self.timeline = Timeline(open_evidence)
        row.addWidget(self.timeline, 1)
        self.layout_main.addLayout(row, 35)
        self.update_state({})

    def correct(self):
        zone,ok=QInputDialog.getText(self,'Occupancy reconciliation','Stable zone ID (for example branch or vault):')
        if not ok:return
        value,ok=QInputDialog.getInt(self,'Observed count','Current physical count:',0,0,10000)
        if not ok:return
        reason,ok=QInputDialog.getText(self,'Audit reason','Observation/evidence and reason:')
        if ok and reason.strip():self.correction_requested.emit(zone,value,reason)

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
        self.cameras[name].set_status(status, details)

    @Slot(dict)
    def update_state(self, state):
        session = state.get("session") or {}
        if session.get("id") != self.sid:
            self.captures.hide_images()
            self.sid = session.get("id")
        people = session.get("persons", [])
        entered, exited = session.get("entries", 0), session.get("exits", 0)
        counts = (len(people), sum(bool(p["card_path"]) for p in people),
                  sum(bool(p["face_path"]) for p in people), entered, max(0, entered - exited), exited)
        if self.phase2:
            counts = ('Unknown' if state.get('live_outside') is None else state['live_outside'],
                      state.get('live_inside',0),entered,exited,duration(state.get('duration',0)))
        for metric, n in zip(self.metrics, counts):
            metric.value.setText(str(n))
        stays = state.get("stays", {})
        durations = [f"V{track}    {duration(elapsed)}" for track, elapsed in stays.items()]
        uncertain = entered - exited - len(stays)
        if uncertain > 0:
            durations.append(f"Uncertain individual duration for {uncertain} occupants")
        self.metrics[4].setToolTip("\n".join(durations))
        for name, key in (("entrance", "visible"), ("vault", "vault_visible")):
            camera = self.cameras[name]
            if camera.visible != state.get(key, 0):
                camera.visible = state.get(key, 0)
                camera.repaint_views()
        self.instruction.setText(" ".join(state.get("instruction", "WAITING FOR PERSON").splitlines()))
        self.workflow.setText(state.get("workflow", "SYSTEM READY"))
        for label, value in zip(self.values, (self.sid or "—", clock(session.get("start")),
                                             duration(state.get("duration", 0)),
                                             duration(state.get("occupied", 0)))):
            label.setText(value)
        if people != self.captures.records:
            self.captures.populate(people)
        if self.phase2:
            events=state.get('events',[])
            # A rolling timeline is independent of whether a vault visit has begun.
            identity='events-'+events[0]['id'] if events else None
            self.timeline.update_session(dict(id=identity,events=events,status='OBSERVED'))
        else:
            self.timeline.update_session(session)
