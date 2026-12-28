"""Local YOLO detection. Only load trusted model files."""
import os
from pathlib import Path
from threading import Lock

import numpy as np


_init_lock = Lock()


def offline_environment(root):
    """Call before importing Ultralytics, including its tracker modules."""
    os.environ.update(YOLO_OFFLINE="true", YOLO_AUTOINSTALL="false", YOLO_VERBOSE="false")
    os.environ.setdefault("YOLO_CONFIG_DIR", str(Path(root).resolve() / "storage"))


def model_path(root, settings):
    filename = settings["path"]
    if "://" in filename or filename.startswith(("//", "\\\\")):
        raise ValueError("Select local weights")
    path = (Path(root) / filename).resolve()
    if str(path).startswith(("//", "\\\\")) or "'" in str(path):
        raise ValueError("Unsupported local path")
    if not path.exists():
        raise FileNotFoundError
    if settings["backend"] == "openvino":
        if not path.is_dir() or not path.name.endswith("_openvino_model"):
            raise ValueError("Select the exported OpenVINO directory")
        xml = list(path.glob("*.xml"))
        if len(xml) != 1 or not xml[0].with_suffix(".bin").is_file() or not (path / "metadata.yaml").is_file():
            raise ValueError("Incomplete OpenVINO export")
    elif not path.is_file() or path.suffix not in (".pt", ".onnx") or not path.stat().st_size:
        raise ValueError("Unsupported or empty weights")
    return path


def canonical_name(value):
    return "".join(c for c in str(value).casefold() if c.isalnum())


class YoloDetector:
    """Map explicit class names to application labels. Never assume class zero."""
    key: str
    labels: dict[str, str]

    def __init__(self, root, cfg):
        self.cfg = dict(cfg["models"][self.key])
        self.model = None
        self.classes = {}
        self.lock = Lock()
        if not self.cfg["enabled"]:
            self.status = "Disabled"
            return
        try:
            path = model_path(root, self.cfg)
        except FileNotFoundError:
            self.status = "Missing"
            return
        except (ValueError, OSError):
            self.status = "Invalid"
            return
        self.status = "Loading failed"
        try:
            with _init_lock:
                offline_environment(root)
                self._load(path)
        except Exception:
            # Library errors may contain details of local paths or training data.
            self.model = None

    def _load(self, path):
        from ultralytics import YOLO
        from ultralytics.utils import checks

        # Some legacy names would cause the loader to look for a different file.
        if checks.check_yolov5u_filename(str(path), verbose=False) != str(path):
            self.status = "Invalid"
            return
        model = YOLO(str(path), task="detect", verbose=False)
        if model.task != "detect":
            self.status = "Invalid"
            return
        self.options = {
            "device": "intel:cpu" if self.cfg["backend"] == "openvino" else "cpu",
            "imgsz": self.cfg["imgsz"], "conf": self.cfg["confidence"], "iou": self.cfg["iou"],
            "save": False, "save_txt": False, "show": False, "verbose": False,
        }
        # Initialize the persistent predictor once. Use its actual class metadata,
        # including for exported models, without loading a second backend.
        probe = model.predict(np.zeros((64, 64, 3), dtype=np.uint8), **self.options)[0]
        for index, name in probe.names.items():
            label = self.labels.get(canonical_name(name))
            if label:
                self.classes[int(index)] = label
        if not self.classes or probe.boxes is None:
            self.status = "Invalid"
            return
        self.options["classes"] = list(self.classes)
        self.model = model
        self.status = "Loaded"

    def labeled(self, frame):
        with self.lock:
            if self.model is None:
                return []
            try:
                result = self.model.predict(frame, **self.options)[0]
                height, width = frame.shape[:2]
                detections = []
                for x1, y1, x2, y2, score, index in result.boxes.data.cpu().tolist():
                    label = self.classes.get(int(index))
                    x1, y1 = max(0, round(x1)), max(0, round(y1))
                    x2, y2 = min(width, round(x2)), min(height, round(y2))
                    if label and min(x2 - x1, y2 - y1) >= self.cfg["min_size"]:
                        detections.append((x1, y1, x2, y2, score, label))
                return detections
            except Exception:
                self.status = "Loading failed"
                self.model = None
                # Distinguish model failure from a valid, empty observation.
                raise RuntimeError("YOLO inference failed") from None

    def detect(self, frame):
        return [detection[:5] for detection in self.labeled(frame)]


class PersonDetector(YoloDetector):
    key = "person"
    labels = {"person": "person"}
