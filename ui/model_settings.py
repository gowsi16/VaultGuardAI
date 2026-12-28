from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton)

from ui.widgets.settings import (SettingsPage, caption, checkbox, choices, form,
                                 numeric, panel, values)

MODEL_NAMES = {"person": "Person", "id_card": "ID card", "face": "Face", "door": "Door"}


class ModelSettings(SettingsPage):
    def __init__(self, cfg, save):
        super().__init__(cfg, save, "AI model settings",
                         "Select trusted local weights and tune the inference pipeline.")
        self.models = {}
        self.status = {}
        detectors, body = panel("Detection models")
        grid = QGridLayout()
        grid.setSpacing(9)
        grid.setVerticalSpacing(5)
        grid.setColumnStretch(1, 1)
        body.addLayout(grid)
        labels = ("Enabled", "Model path", "", "Engine", "Confidence", "IoU",
                  "Inference size", "Min. size", "Current status")
        for column, label in enumerate(labels):
            grid.addWidget(caption(label), 0, column)
        for row, (name, label) in enumerate(MODEL_NAMES.items(), start=1):
            model = cfg["models"][name]
            options = [("CPU", "cpu")]
            if name != "face":
                options.append(("OpenVINO", "openvino"))
            fields = {
                "enabled": checkbox(label, model["enabled"]),
                "path": QLineEdit(model["path"]),
                "backend": choices(options, model["backend"]),
                "confidence": numeric(model["confidence"], (0.0, 1.0)),
                "iou": numeric(model["iou"], (0.0, 1.0)),
                "imgsz": numeric(model["imgsz"], (32, 4096), " px"),
                "min_size": numeric(model["min_size"], (1, 4096), " px"),
            }
            fields["imgsz"].setSingleStep(32)
            fields["path"].setMinimumHeight(30)
            fields["path"].setMinimumWidth(145)
            fields["path"].setCursorPosition(0)
            self.models[name] = fields
            browse = QPushButton("…")
            browse.setToolTip("Select a model file or OpenVINO directory")
            browse.setAccessibleName("Choose " + label + " model")
            browse.setMinimumHeight(30)
            browse.clicked.connect(lambda _, key=name: self._browse(key))
            self.status[name] = QLabel()
            self.status[name].setAlignment(Qt.AlignCenter)
            self.status[name].setMinimumWidth(115)
            self.set_status(name, "Checking" if model["enabled"] else "Disabled")
            widgets = [fields["enabled"], fields["path"], browse, fields["backend"],
                       fields["confidence"], fields["iou"], fields["imgsz"], fields["min_size"],
                       self.status[name]]
            for column, widget in enumerate(widgets):
                grid.addWidget(widget, row, column)
        body.addWidget(caption("YuNet uses OpenCV on the CPU. For OpenVINO, choose an exported model "
                               "directory. Load only weights from a trusted source.", True))
        self.content.addWidget(detectors)
        columns = QHBoxLayout()
        columns.setSpacing(14)
        self.content.addLayout(columns)
        quality, body = panel("Capture quality")
        self.system_fields(form(body), [
            ("Inference frequency", "inference_fps", " fps"),
            ("Minimum sharpness", "blur_threshold", ""),
            ("Stable capture time", "stable_seconds", " s"),
            ("Minimum stable frames", "capture_frames", " frames"),
        ])
        body.addWidget(caption("Sharpness uses the variance of the Laplacian. A higher threshold "
                               "rejects more blurred images.", True))
        body.addStretch()
        columns.addWidget(quality, 1)
        tracking, body = panel("ByteTrack")
        rows = form(body)
        rows.setVerticalSpacing(6)
        self.system_fields(rows, [
            ("High threshold", "track_high_thresh", ""),
            ("Low threshold", "track_low_thresh", ""),
            ("New track threshold", "new_track_thresh", ""),
            ("Match threshold", "match_thresh", ""),
            ("Lost track buffer", "track_buffer", " frames"),
        ])
        columns.addWidget(tracking, 1)
        self.content.addStretch()

    def _browse(self, name):
        fields = self.models[name]
        if fields["backend"].currentData() == "openvino":
            path = QFileDialog.getExistingDirectory(self, "Choose OpenVINO model directory")
        else:
            formats = "YuNet (*.onnx)" if name == "face" else "YOLO (*.pt *.onnx)"
            path, _ = QFileDialog.getOpenFileName(self, "Choose model weights", "", formats)
        if path:
            fields["path"].setText(path)

    def set_status(self, name, status):
        label = self.status[name]
        label.setText("MODEL MISSING" if status == "Missing" else status)
        text, bg = {
            "Loaded": ("#067a56", "#e2f7ef"),
            "Missing": ("#9a5805", "#fff4de"),
            "Invalid": ("#b52137", "#fff0f1"),
            "Loading failed": ("#b52137", "#fff0f1"),
        }.get(status, ("#586984", "#edf2f9"))
        label.setStyleSheet(f"color:{text};background:{bg};border-radius:8px;"
                            "font-size:11px;font-weight:600;padding:5px;")

    def collect(self, result):
        super().collect(result)
        result["models"] = {name: values(fields) for name, fields in self.models.items()}
