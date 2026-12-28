from copy import deepcopy
from PySide6.QtCore import Signal

from PySide6.QtWidgets import (QButtonGroup, QFileDialog, QHBoxLayout, QLineEdit, QInputDialog, QDialog, QFormLayout, QDialogButtonBox, QVBoxLayout, QLabel,
                               QPushButton, QStackedWidget, QWidget)

from config import RESOLUTIONS
from config import default_config
from ui.roi_editor import RoiEditor
from ui.widgets.settings import (SettingsPage, caption, checkbox, choices, form,
                                 numeric, panel, values)


class CameraForm(QWidget):
    def __init__(self, name, cfg):
        super().__init__()
        camera = cfg["cameras"][name]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        source, body = panel("Camera source")
        layout.addWidget(source, 4)
        self.status = caption("Waiting for connection", True)
        body.addWidget(self.status)
        self.fields = {
            "type": choices([("USB camera", "usb"), ("RTSP stream", "rtsp"),
                             ("IP camera", "ip"), ("Video file", "file"),
                             ("Disabled", "disabled")], camera["type"]),
            "index": numeric(camera["index"], (0, 256)),
            "url": QLineEdit(camera["url"]),
            "file": QLineEdit(camera["file"]),
            "resolution": choices([(f"{w} × {h}", [w, h]) for w, h in RESOLUTIONS],
                                  camera["resolution"]),
            "fps": numeric(camera["fps"], (1, 120), " fps"),
            "rotation": choices([(f"{d}°", d) for d in (0, 90, 180, 270)], camera["rotation"]),
            "flip": checkbox("Flip horizontally", camera["flip"]),
            "reconnect_seconds": numeric(camera["reconnect_seconds"], (0.25, 3600), " s"),
            "offset_seconds": numeric(camera["offset_seconds"], (0.0, 86400), " s"),
            "ai_fps": numeric(camera.get('ai_fps', cfg['system']['inference_fps']), (1, 60)),
            "timeout": numeric(camera.get('timeout', 3.0), (0.25, 120.0), ' s'),
            "auto_reconnect": checkbox('Automatic reconnection', camera.get('auto_reconnect', True)),
            "name": QLineEdit(camera.get('name', name)),
        }
        self.fields["url"].setPlaceholderText("e.g. ${VAULT_CAMERA}")
        self.camera_id = name
        self.fields["file"].setPlaceholderText("MP4 or AVI")
        file_picker = QWidget()
        file_row = QHBoxLayout(file_picker)
        file_row.setContentsMargins(0, 0, 0, 0)
        file_row.addWidget(self.fields["file"], 1)
        browse = QPushButton("Browse")
        browse.clicked.connect(self.browse)
        file_row.addWidget(browse)
        self.rows = form(body)
        for label, key in (("Source type", "type"), ("USB index", "index"),
                           ("Stream URL", "url"), ("Recording", "file"),
                           ("Start offset", "offset_seconds"), ("Resolution", "resolution"),
                           ("Frame rate", "fps"), ("Rotation", "rotation"),
                           ("Reconnect after", "reconnect_seconds")):
            widget = file_picker if key == "file" else self.fields[key]
            self.rows.addRow(label, widget)
        body.addWidget(self.fields["flip"])
        for label, key in [('Camera name', 'name'), ('AI processing FPS', 'ai_fps'), ('Connection timeout', 'timeout')]:
            self.rows.addRow(label, self.fields[key])
        body.addWidget(self.fields['auto_reconnect'])
        credentials = QPushButton('Configure protected RTSP credentials')
        credentials.clicked.connect(self.credentials)
        body.addWidget(credentials)
        self.help = caption("", True)
        body.addWidget(self.help)
        body.addStretch()
        self.fields["type"].currentIndexChanged.connect(self._source_changed)
        self._source_changed()
        regions, body = panel("Monitoring regions")
        self.editor = RoiEditor(name, cfg["roi"][name])
        body.addWidget(self.editor, 1)
        layout.addWidget(regions, 6)

    def _source_changed(self):
        kind = self.fields["type"].currentData()
        visible = [kind == "usb", kind in ("rtsp", "ip"), kind == "file", kind == "file",
                   kind == "usb", kind == "usb", kind != "disabled",
                   kind in ("usb", "rtsp", "ip")]
        for index, show in enumerate(visible, start=1):
            self.rows.setRowVisible(index, show)
        self.fields["flip"].setVisible(kind != "disabled")
        if kind == "file":
            self.help.setText("The start offset skips this many seconds at the beginning of the recording.")
        elif kind in ("rtsp", "ip"):
            self.help.setText("For authenticated streams, put the complete URL in an environment "
                              "variable and enter its name as ${VAULT_CAMERA}.")
        elif kind == "usb":
            self.help.setText("The camera may deliver a different frame rate or resolution. "
                              "Actual values appear above when available.")
        else:
            self.help.setText("This camera will be disabled after restart.")

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose video", "", "Recordings (*.mp4 *.avi)")
        if path:
            self.fields["file"].setText(path)

    def credentials(self):
        from urllib.parse import quote
        from services.credentials import CredentialStore
        from config import _validate_url
        dialog = QDialog(self); dialog.setWindowTitle('OS-protected camera credentials')
        layout = QVBoxLayout(dialog); rows = QFormLayout(); layout.addLayout(rows)
        fields = {key: QLineEdit(value) for key,value in [('host',''), ('port','554'), ('username',''), ('password',''), ('stream','/') ]}
        fields['password'].setEchoMode(QLineEdit.Password)
        for key, field in fields.items(): rows.addRow(key.title(), field)
        show = checkbox('Show password', False)
        show.toggled.connect(lambda checked: fields['password'].setEchoMode(QLineEdit.Normal if checked else QLineEdit.Password))
        layout.addWidget(show)
        error = QLabel(); error.setWordWrap(True); layout.addWidget(error)
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel); layout.addWidget(actions)
        actions.rejected.connect(dialog.reject)
        def save():
            try:
                host = fields['host'].text().strip(); port = int(fields['port'].text())
                if not 1 <= port <= 65535 or not host or any(c in host for c in '/@?#'):
                    raise ValueError('Enter a valid camera host and port.')
                username = quote(fields['username'].text(), safe=''); password = quote(fields['password'].text(), safe='')
                path = fields['stream'].text().strip()
                url = f'rtsp://{username}:{password}@{host}:{port}/' + path.lstrip('/')
                _validate_url(url, secret=True)
                reference = CredentialStore().save(self.camera_id, url)
                self.fields['url'].setText(reference)
                self.fields['type'].setCurrentIndex(self.fields['type'].findData('rtsp'))
                fields['password'].clear(); dialog.accept()
            except (ValueError, OSError):
                error.setText('Could not store credentials. Check host/port and OS keyring availability. Environment-variable URLs remain supported.')
        actions.accepted.connect(save); dialog.exec()


class CameraSettings(SettingsPage):
    test_requested = Signal(str, dict)
    reconnect_requested = Signal(str)
    disconnect_requested = Signal(str)
    def __init__(self, cfg, save):
        super().__init__(cfg, save, "Camera configuration",
                         "Configure both sources and draw regions on the current camera view.")
        controls = QHBoxLayout()
        self.content.addLayout(controls)
        self.pages = QStackedWidget()
        self.cameras = {}
        self.buttons = QButtonGroup(self)
        self.controls = controls
        for i, name in enumerate(cfg['cameras']):
            label = cfg['cameras'][name].get('name', name.title())
            page = CameraForm(name, cfg)
            self.cameras[name] = page
            self.pages.addWidget(page)
            button = QPushButton(label)
            button.setMinimumSize(137, 34)
            button.setCheckable(True)
            button.setStyleSheet("QPushButton:checked {background:#e5efff;border:1px solid #8db5ff;"
                                 "color:#194fb6;font-weight:600;}")
            button.setChecked(i == 0)
            controls.addWidget(button)
            self.buttons.addButton(button, i)
        self.buttons.idClicked.connect(self.pages.setCurrentIndex)
        controls.addStretch()
        add = QPushButton('Add camera')
        add.clicked.connect(self.add_camera)
        controls.addWidget(add)
        remove = QPushButton('Delete camera')
        remove.clicked.connect(self.delete_camera)
        controls.addWidget(remove)
        test = QPushButton('Test connection')
        test.clicked.connect(self.test_camera); controls.addWidget(test)
        reconnect = QPushButton('Reconnect')
        reconnect.clicked.connect(lambda: self.reconnect_requested.emit(self.current_camera()))
        controls.addWidget(reconnect)
        if cfg['system']['developer_mode']:
            disconnect = QPushButton('Simulate disconnect')
            disconnect.clicked.connect(lambda: self.disconnect_requested.emit(self.current_camera()))
            controls.addWidget(disconnect)
        self.mode = checkbox("Synchronized video test", cfg["system"]["video_mode"])
        self.mode.setToolTip("Play both recordings together from the configured start offsets.")
        self.mode.toggled.connect(self._synchronize)
        controls.addWidget(self.mode)
        self.content.addWidget(self.pages, 1)
        self._synchronize(self.mode.isChecked())

    def current_camera(self):
        return next(k for k,v in self.cameras.items() if v is self.pages.currentWidget())

    def test_camera(self):
        name = self.current_camera()
        self.test_requested.emit(name, values(self.cameras[name].fields))

    def add_camera(self):
        name, ok = QInputDialog.getText(self, 'Add camera', 'Unique camera ID (letters, digits, underscore):')
        if not ok or not name or name in self.cameras:
            return
        import re
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', name):
            self.error.setText('Invalid camera ID.'); self.error.show(); return
        cfg = deepcopy(self.cfg)
        cfg['cameras'][name] = deepcopy(default_config()['cameras']['entrance'])
        cfg['cameras'][name]['type'] = 'disabled'
        cfg['roi'][name] = deepcopy(default_config()['roi']['vault'])
        page = CameraForm(name, cfg)
        self.cameras[name] = page
        index = self.pages.addWidget(page)
        button = QPushButton(name)
        button.setCheckable(True)
        self.buttons.addButton(button, index)
        self.controls.insertWidget(0, button)
        button.setChecked(True)
        self.pages.setCurrentIndex(index)

    def delete_camera(self):
        page = self.pages.currentWidget()
        name = next((k for k, v in self.cameras.items() if v is page), None)
        if name in ('entrance', 'vault'):
            self.error.setText('The original cameras support legacy sessions. Disable their source to retain historical compatibility.')
            self.error.show(); return
        if name:
            index = self.pages.indexOf(page)
            button = self.buttons.button(index)
            if button:
                self.buttons.removeButton(button); button.deleteLater()
            self.pages.removeWidget(page); page.deleteLater()
            del self.cameras[name]
            for i in range(self.pages.count()):
                current = self.pages.widget(i)
                key = next(k for k, v in self.cameras.items() if v is current)
                for b in self.buttons.buttons():
                    if b.text() in (key, self.cfg['cameras'].get(key, {}).get('name', key.title())):
                        self.buttons.setId(b, i)

    def _synchronize(self, enabled):
        for name, page in self.cameras.items():
            field = page.fields["type"]
            if enabled:
                field.setCurrentIndex(field.findData("file"))
            elif not field.isEnabled():
                field.setCurrentIndex(field.findData(self.cfg["cameras"].get(name, {'type':'disabled'})["type"]))
            field.setEnabled(not enabled)

    def set_frame(self, name, frame):
        page = self.cameras[name]
        if page.isVisible():
            page.editor.canvas.set_frame(frame)

    def set_camera(self, name, status, details):
        page = self.cameras[name]
        page.status.setText("   •   ".join(filter(None, (status, details))))

    def collect(self, result):
        result["system"]["video_mode"] = self.mode.isChecked()
        result['cameras'] = {}
        result['roi'] = {}
        for name, page in self.cameras.items():
            result["cameras"][name] = values(page.fields)
            defaults = dict(ai_fps=self.cfg['system']['inference_fps'], timeout=3.0, auto_reconnect=True, name=name)
            for key, default in defaults.items():
                if key not in self.cfg['cameras'].get(name, {}) and result['cameras'][name][key] == default:
                    result['cameras'][name].pop(key)
            result["roi"][name] = deepcopy(page.editor.shapes)
