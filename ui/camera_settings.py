from copy import deepcopy
import re
import subprocess

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QScrollArea, QStackedWidget,
                               QVBoxLayout, QWidget)

from config import (RESOLUTIONS, _ENVIRONMENT, default_config, normalize_camera_url,
                    url_needs_protection, validate_config)
from services import credentials as credential_service
from ui.roi_editor import RoiEditor
from ui.widgets.settings import (SettingsPage, caption, checkbox, choices, form,
                                 numeric, panel, values)


DEFAULT_ZONES = [
    ("Vault Room", "vault"),
    ("Vault Entrance", "entrance"),
    ("Branch Entrance", "branch"),
]


def _prepare_url_field(raw_value):
    text = raw_value.strip()
    if not text or text.startswith("vault-secret:") or _ENVIRONMENT.fullmatch(text):
        return text, False
    normalized = normalize_camera_url(text)
    return normalized, url_needs_protection(normalized)


def _secret_url_input(initial_text, placeholder):
    container = QWidget()
    row = QHBoxLayout(container)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    line = QLineEdit(initial_text)
    line.setPlaceholderText(placeholder)
    line.setEchoMode(QLineEdit.Password)
    toggle = QPushButton("Show")
    toggle.setCheckable(True)
    toggle.setMinimumWidth(62)

    def _toggle(checked):
        line.setEchoMode(QLineEdit.Normal if checked else QLineEdit.Password)
        toggle.setText("Hide" if checked else "Show")

    toggle.toggled.connect(_toggle)
    row.addWidget(line, 1)
    row.addWidget(toggle)
    return container, line, toggle


class CameraForm(QWidget):
    def __init__(self, name, cfg, zones=None, assigned_zone=None):
        super().__init__()
        self.camera_id = name
        camera = cfg["cameras"][name]
        self._secret_cache = {}

        zone_list = zones if zones is not None else DEFAULT_ZONES
        zone_ids = {zid for _, zid in zone_list}
        default_zone = name if name in zone_ids else ""
        if assigned_zone is not None:
            current_zone = assigned_zone
        elif "zone_id" in camera:
            current_zone = camera["zone_id"]
        else:
            current_zone = default_zone
        self._default_zone = current_zone
        zone_choices = [("Unassigned", "")] + list(zone_list)
        if current_zone and current_zone not in zone_ids:
            zone_choices.append((current_zone, current_zone))

        initial_url, cached_url = self._load_secret(camera["url"])
        if cached_url:
            self._secret_cache["url"] = cached_url
        initial_sub, cached_sub = self._load_secret(camera.get("substream_url", ""))
        if cached_sub:
            self._secret_cache["substream_url"] = cached_sub

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        source, body = panel("Camera source")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.setWidget(source)
        layout.addWidget(scroll, 4)

        self.status = caption("Waiting for connection", True)
        body.addWidget(self.status)

        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.PlainText)
        self.feedback.hide()
        body.addWidget(self.feedback)

        url_widget, url_line, self.url_toggle = _secret_url_input(
            initial_url,
            "rtsp://admin:Admin%40123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0",
        )
        sub_widget, sub_line, self.substream_toggle = _secret_url_input(
            initial_sub,
            "Optional rtsp://... substream or ${SUBSTREAM_URL}",
        )

        self.fields = {
            "name": QLineEdit(camera.get("name", name)),
            "zone_id": choices(zone_choices, current_zone),
            "count_category": choices([("Inside Vault", "inside"), ("Outside Vault", "outside"),
                                       ("Exclude from totals", "exclude")],
                                      camera.get("count_category", "inside" if current_zone == "vault" else "outside")),
            "type": choices([("RTSP stream", "rtsp"), ("IP camera", "ip"),
                             ("USB camera", "usb"), ("Video file", "file"),
                             ("Disabled", "disabled")], camera["type"]),
            "url": url_line,
            "substream_url": sub_line,
            "index": numeric(camera["index"], (0, 256)),
            "file": QLineEdit(camera["file"]),
            "offset_seconds": numeric(camera["offset_seconds"], (0.0, 86400), " s"),
            "resolution": choices([(f"{w} × {h}", [w, h]) for w, h in RESOLUTIONS],
                                  camera["resolution"]),
            "fps": numeric(camera["fps"], (1, 120), " fps"),
            "rotation": choices([(f"{d}°", d) for d in (0, 90, 180, 270)], camera["rotation"]),
            "reconnect_seconds": numeric(camera["reconnect_seconds"], (0.25, 3600), " s"),
            "ai_fps": numeric(camera.get("ai_fps", cfg["system"]["inference_fps"]), (1, 60)),
            "timeout": numeric(camera.get("timeout", 3.0), (0.25, 120.0), " s"),
            "preview_resolution": choices([(f"{w} x {h}", [w, h]) for w, h in RESOLUTIONS],
                                          camera.get("preview_resolution", [1280, 720])),
            "inference_resolution": numeric(camera.get("inference_resolution", 640), (320, 1920)),
            "recording_fps": numeric(camera.get("recording_fps", 5), (1, 30)),
            "flip": checkbox("Flip horizontally", camera["flip"]),
            "vertical_flip": checkbox("Flip vertically", camera.get("vertical_flip", False)),
            "auto_reconnect": checkbox("Automatic reconnection", camera.get("auto_reconnect", True)),
        }
        self.fields["file"].setPlaceholderText("MP4 or AVI")
        file_picker = QWidget()
        file_row = QHBoxLayout(file_picker)
        file_row.setContentsMargins(0, 0, 0, 0)
        file_row.addWidget(self.fields["file"], 1)
        browse = QPushButton("Browse")
        browse.clicked.connect(self.browse)
        file_row.addWidget(browse)

        self.rows = form(body)
        form_items = [
            ("Camera Name", "name", self.fields["name"]),
            ("Zone", "zone_id", self.fields["zone_id"]),
            ("Count Category", "count_category", self.fields["count_category"]),
            ("Source type", "type", self.fields["type"]),
            ("RTSP URL", "url", url_widget),
            ("Substream URL (optional)", "substream_url", sub_widget),
            ("USB index", "index", self.fields["index"]),
            ("Recording", "file", file_picker),
            ("Start offset", "offset_seconds", self.fields["offset_seconds"]),
            ("Resolution", "resolution", self.fields["resolution"]),
            ("Frame rate", "fps", self.fields["fps"]),
            ("Rotation", "rotation", self.fields["rotation"]),
            ("Reconnect after", "reconnect_seconds", self.fields["reconnect_seconds"]),
            ("AI processing FPS", "ai_fps", self.fields["ai_fps"]),
            ("Connection timeout", "timeout", self.fields["timeout"]),
            ("Preview resolution", "preview_resolution", self.fields["preview_resolution"]),
            ("Inference input size", "inference_resolution", self.fields["inference_resolution"]),
            ("Recording FPS", "recording_fps", self.fields["recording_fps"]),
        ]
        for label_text, _key, widget in form_items:
            self.rows.addRow(label_text, widget)

        checks = QHBoxLayout()
        checks.setSpacing(12)
        for key in ("flip", "vertical_flip", "auto_reconnect"):
            checks.addWidget(self.fields[key])
        checks.addStretch()
        body.addLayout(checks)

        self.test_button = QPushButton("Test Connection")
        self.connect_button = QPushButton("Connect Camera")
        self.disconnect_button = QPushButton("Disconnect")
        self.save_button = QPushButton("Save Configuration")
        self.save_button.setObjectName("primary")
        self.remove_button = QPushButton("Remove Camera")
        self.roi_button = QPushButton("Configure ROI")
        self.roi_button.clicked.connect(lambda: self.editor.canvas.setFocus())
        self.remove_button.setStyleSheet("color:#bc2941;")

        actions_top = QHBoxLayout()
        actions_top.addWidget(self.test_button)
        actions_top.addWidget(self.connect_button)
        actions_bottom = QHBoxLayout()
        actions_bottom.addWidget(self.disconnect_button)
        actions_bottom.addWidget(self.save_button)
        actions_remove = QHBoxLayout()
        actions_remove.addWidget(self.remove_button)
        actions_remove.addWidget(self.roi_button)
        body.addLayout(actions_top)
        body.addLayout(actions_bottom)
        body.addLayout(actions_remove)

        self.help = caption("", True)
        body.addWidget(self.help)
        body.addStretch()

        self.fields["url"].textEdited.connect(self._on_url_edited)
        self.fields["type"].currentIndexChanged.connect(self._source_changed)
        self._source_changed()

        regions, preview_body = panel("Live Preview & Monitoring Regions")
        self.editor = RoiEditor(name, cfg["roi"][name])
        preview_body.addWidget(self.editor, 1)
        layout.addWidget(regions, 7)

    @staticmethod
    def _load_secret(raw_value):
        if isinstance(raw_value, str) and raw_value.startswith("vault-secret:"):
            ref = raw_value.removeprefix("vault-secret:")
            try:
                loaded = credential_service.CredentialStore().load(ref)
                return loaded, (raw_value, loaded)
            except Exception:
                return raw_value, None
        return raw_value, None

    def set_feedback(self, message, *, error=False):
        if not message:
            self.feedback.hide()
            self.feedback.clear()
            return
        bg, fg = ("#4b1d29", "#fecaca") if error else ("#173d34", "#9ce6bd")
        self.feedback.setStyleSheet(f"color:{fg}; background:{bg}; padding:8px 10px; border-radius:6px;")
        self.feedback.setText(message)
        self.feedback.show()

    def _on_url_edited(self, text):
        stripped = text.strip().lower()
        kind = self.fields["type"].currentData()
        if stripped.startswith(("rtsp://", "rtsps://")) and kind in ("usb", "disabled", "file"):
            self.fields["type"].setCurrentIndex(self.fields["type"].findData("rtsp"))
        elif stripped.startswith(("http://", "https://")) and kind in ("usb", "disabled", "file"):
            self.fields["type"].setCurrentIndex(self.fields["type"].findData("ip"))

    def _source_changed(self):
        kind = self.fields["type"].currentData()
        self.rows.setRowVisible(self.fields["substream_url"].parentWidget(), kind in ("rtsp", "ip"))
        self.rows.setRowVisible(self.fields["index"], kind == "usb")
        self.rows.setRowVisible(self.fields["file"].parentWidget(), kind == "file")
        self.rows.setRowVisible(self.fields["offset_seconds"], kind == "file")
        self.rows.setRowVisible(self.fields["resolution"], kind == "usb")
        self.rows.setRowVisible(self.fields["fps"], kind == "usb")
        self.rows.setRowVisible(self.fields["rotation"], kind != "disabled")
        self.rows.setRowVisible(self.fields["reconnect_seconds"], kind in ("usb", "rtsp", "ip"))
        self.fields["flip"].setVisible(kind != "disabled")
        self.fields["vertical_flip"].setVisible(kind != "disabled")
        if kind == "file":
            self.help.setText("The start offset skips this many seconds at the beginning of the recording.")
        elif kind in ("rtsp", "ip"):
            self.help.setText("Enter an RTSP or HTTP URL directly (credentials are encrypted in OS storage on save) "
                              "or use ${VAULT_CAMERA}. Use Test Connection or Connect Camera to preview.")
        elif kind == "usb":
            self.help.setText("The camera may deliver a different frame rate or resolution. "
                              "Paste an rtsp:// URL above to switch to an IP/RTSP camera.")
        else:
            self.help.setText("Camera disabled. Paste an RTSP URL above or select a source type to enable it.")

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose video", "", "Recordings (*.mp4 *.avi)")
        if path:
            self.fields["file"].setText(path)


class CameraSettings(SettingsPage):
    test_requested = Signal(str, dict)
    connect_requested = Signal(str, dict)
    disconnect_requested = Signal(str)
    preview_requested = Signal(str)

    def __init__(self, cfg, save, store=None):
        super().__init__(cfg, save, "Camera configuration",
                         "Configure cameras independently with a single RTSP URL, zone assignment, and live preview.")
        self.apply.setText("Save Configuration")
        self.store = store
        controls = QHBoxLayout()
        self.content.addLayout(controls)
        self.pages = QStackedWidget()
        self.cameras = {}
        self.tab_buttons = {}
        self.buttons = QButtonGroup(self)
        self.controls = controls

        zones, assigned = self._zone_metadata()
        for i, name in enumerate(cfg["cameras"]):
            label = cfg["cameras"][name].get("name", name.title())
            page = CameraForm(name, cfg, zones=zones, assigned_zone=assigned.get(name))
            self._register_camera(name, label, page, i, select=(i == 0))
        self.buttons.idClicked.connect(self._switch_camera_tab)

        controls.addStretch()
        add = QPushButton("Add Camera")
        add.clicked.connect(self.add_camera)
        controls.addWidget(add)

        self.mode = checkbox("Synchronized video test", cfg["system"]["video_mode"])
        self.mode.setVisible(cfg["system"]["developer_mode"])
        self.mode.setToolTip("Play both recordings together from the configured start offsets.")
        self.mode.toggled.connect(self._synchronize)
        controls.addWidget(self.mode)
        self.content.addWidget(self.pages, 1)
        self._synchronize(self.mode.isChecked())

    def _switch_camera_tab(self, index):
        self.pages.setCurrentIndex(index)
        if self.cameras:
            self.preview_requested.emit(self.current_camera())

    def showEvent(self, event):
        super().showEvent(event)
        if self.cameras:
            self.preview_requested.emit(self.current_camera())

    def _zone_metadata(self):
        if self.store is None:
            return DEFAULT_ZONES, {}
        zones = [(z.get("name") or z["id"], z["id"]) for z in self.store.configs("zones")]
        assigned = {c["id"]: c.get("zone_id") or "" for c in self.store.configs("configured_cameras")}
        return zones or DEFAULT_ZONES, assigned

    def _register_camera(self, name, label, page, insert_index, *, select=False):
        button = QPushButton(label)
        button.setMinimumSize(128, 34)
        button.setCheckable(True)
        button.setStyleSheet("QPushButton:checked {background:#20365c;border:1px solid #8db5ff;"
                             "color:#dbe7f5;font-weight:600;}")
        self.cameras[name] = page
        self.tab_buttons[name] = button
        index = self.pages.addWidget(page)
        self.controls.insertWidget(insert_index, button)
        self.buttons.addButton(button, index)
        if select:
            button.setChecked(True)
            self.pages.setCurrentIndex(index)
        page.test_button.clicked.connect(lambda _=False, n=name: self.test_camera(n))
        page.connect_button.clicked.connect(lambda _=False, n=name: self.connect_camera(n))
        page.disconnect_button.clicked.connect(lambda _=False, n=name: self.disconnect_camera(n))
        page.save_button.clicked.connect(self.submit)
        page.remove_button.clicked.connect(lambda _=False, n=name: self.remove_camera(n))
        page.roi_button.clicked.connect(lambda _=False, n=name: self.preview_requested.emit(n))
        page.fields["name"].textChanged.connect(lambda text, n=name: self._update_tab_label(n, text))

    def _update_tab_label(self, name, text):
        button = self.tab_buttons.get(name)
        if button:
            button.setText(text.strip() or name)

    def current_camera(self):
        return next(k for k, v in self.cameras.items() if v is self.pages.currentWidget())

    def _prepare_action_config(self, name):
        self.error.hide()
        page = self.cameras[name]
        page.set_feedback("")
        cfg = values(page.fields)
        if cfg["type"] == "disabled":
            raw_url = cfg.get("url", "")
            if raw_url.startswith(("rtsp://", "rtsps://")):
                page.fields["type"].setCurrentIndex(page.fields["type"].findData("rtsp"))
                cfg = values(page.fields)
            elif raw_url.startswith(("http://", "https://")):
                page.fields["type"].setCurrentIndex(page.fields["type"].findData("ip"))
                cfg = values(page.fields)
            else:
                raise ValueError("Select a camera source type or enter an RTSP URL first.")
        if cfg["type"] in ("rtsp", "ip"):
            if not cfg.get("url"):
                raise ValueError("Enter an RTSP URL before testing or connecting.")
            for key in ("url", "substream_url"):
                if cfg.get(key):
                    cfg[key], _ = _prepare_url_field(cfg[key])
        return page, cfg

    def test_camera(self, name=None):
        name = name or self.current_camera()
        try:
            page, cfg = self._prepare_action_config(name)
        except ValueError as exc:
            self.cameras[name].set_feedback(str(exc), error=True)
            return
        page.set_feedback("Testing connection...")
        self.test_requested.emit(name, cfg)

    def connect_camera(self, name=None):
        name = name or self.current_camera()
        try:
            page, cfg = self._prepare_action_config(name)
        except ValueError as exc:
            self.cameras[name].set_feedback(str(exc), error=True)
            return
        page.editor.canvas.set_frame(None)
        page.editor.canvas.set_status("Connecting", "Opening camera stream...")
        page.set_feedback("Connecting in background...")
        self.connect_requested.emit(name, cfg)

    def disconnect_camera(self, name=None):
        name = name or self.current_camera()
        page = self.cameras[name]
        page.editor.canvas.set_frame(None)
        page.editor.canvas.set_status("Disconnected", "")
        page.set_feedback("Disconnecting...")
        self.disconnect_requested.emit(name)

    def set_test_result(self, name, ok, message):
        page = self.cameras.get(name)
        if page:
            page.set_feedback(message, error=not ok)

    def add_camera(self):
        if len(self.cameras) >= 6:
            self.error.setText("Maximum six cameras supported.")
            self.error.show()
            return
        name, ok = QInputDialog.getText(self, "Add camera", "Unique camera ID (letters, digits, underscore):")
        if not ok or not name or name in self.cameras:
            return
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name):
            self.error.setText("Invalid camera ID.")
            self.error.show()
            return
        cfg = deepcopy(self.cfg)
        cfg["cameras"][name] = deepcopy(default_config()["cameras"]["entrance"])
        cfg["cameras"][name]["type"] = "disabled"
        cfg["cameras"][name]["name"] = name
        cfg["roi"][name] = deepcopy(default_config()["roi"]["vault"])
        zones, _ = self._zone_metadata()
        page = CameraForm(name, cfg, zones=zones, assigned_zone="")
        self._register_camera(name, name, page, len(self.cameras), select=True)

    def remove_camera(self, name=None):
        self.error.hide()
        name = name or self.current_camera()
        page = self.cameras.get(name)
        if not page:
            return
        if len(self.cameras) <= 1:
            message = "At least one camera is required."
            page.set_feedback(message, error=True)
            self.error.setText(message)
            self.error.show()
            return
        self.disconnect_requested.emit(name)
        button = self.tab_buttons.pop(name, None)
        if button:
            self.buttons.removeButton(button)
            button.deleteLater()
        self.pages.removeWidget(page)
        page.deleteLater()
        del self.cameras[name]
        for i in range(self.pages.count()):
            current = self.pages.widget(i)
            key = next(k for k, v in self.cameras.items() if v is current)
            tab_btn = self.tab_buttons.get(key)
            if tab_btn:
                self.buttons.setId(tab_btn, i)
                tab_btn.setChecked(current is self.pages.currentWidget())

    delete_camera = remove_camera

    def _synchronize(self, enabled):
        for name, page in self.cameras.items():
            field = page.fields["type"]
            if enabled:
                field.setCurrentIndex(field.findData("file"))
            elif not field.isEnabled():
                field.setCurrentIndex(field.findData(self.cfg["cameras"].get(name, {"type": "disabled"})["type"]))
            field.setEnabled(not enabled)

    def set_frame(self, name, frame):
        page = self.cameras.get(name)
        if page and (frame is None or name == self.current_camera() or page.isVisible()):
            page.editor.canvas.set_frame(frame)

    def set_camera(self, name, status, details):
        page = self.cameras.get(name)
        if not page:
            return
        page.status.setText("   •   ".join(filter(None, (status, details))))
        page.editor.canvas.set_status(status, details)
        if status == "Live":
            page.set_feedback("")
        elif status in ("Offline", "Frozen"):
            msg = f"{status}: {details}" if details else f"Camera stream {status.lower()}."
            page.set_feedback(msg, error=True)
        elif status in ("Disconnected", "Disabled"):
            page.editor.canvas.set_frame(None)
            if page.feedback.text() in ("Connecting in background...", "Disconnecting..."):
                page.set_feedback("")

    def collect(self, result):
        result["system"]["video_mode"] = self.mode.isChecked()
        result["cameras"] = {}
        result["roi"] = {}
        pending_secrets = []
        seen_zones = set()
        for name, page in self.cameras.items():
            cam_cfg = values(page.fields)
            zone_id = cam_cfg.get("zone_id", "")
            if zone_id:
                if zone_id in seen_zones:
                    raise ValueError("Each zone can have exactly one assigned camera.")
                seen_zones.add(zone_id)
            for key, suffix in (("url", ""), ("substream_url", "_substream")):
                raw_val = cam_cfg[key]
                cached = page._secret_cache.get(key)
                expected_ref = f"vault-secret:{name}{suffix}"
                if cached and raw_val == cached[1] and cached[0] == expected_ref:
                    cam_cfg[key] = cached[0]
                    continue
                normalized, protect_secret = _prepare_url_field(raw_val)
                if protect_secret:
                    secret_name = f"{name}{suffix}"
                    pending_secrets.append((page, key, cam_cfg, secret_name, normalized))
                    cam_cfg[key] = f"vault-secret:{secret_name}"
                else:
                    cam_cfg[key] = normalized
            result["cameras"][name] = cam_cfg
            defaults = dict(
                ai_fps=self.cfg["system"]["inference_fps"],
                timeout=3.0,
                auto_reconnect=True,
                name=name,
                zone_id=page._default_zone,
                count_category='inside' if page._default_zone == 'vault' else 'outside',
            )
            for key, default in defaults.items():
                if key not in self.cfg["cameras"].get(name, {}) and result["cameras"][name][key] == default:
                    result["cameras"][name].pop(key)
            result["roi"][name] = page.editor.export_shapes()
        if pending_secrets:
            validate_config(result)
            store = credential_service.CredentialStore()
            for page, key, cam_cfg, secret_name, normalized in pending_secrets:
                try:
                    reference = store.save(secret_name, normalized)
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    raise ValueError(
                        "Could not store camera URL in OS protection. "
                        "Check OS keyring availability or use ${VAULT_CAMERA}."
                    ) from None
                cam_cfg[key] = reference
                page._secret_cache[key] = (reference, normalized)
