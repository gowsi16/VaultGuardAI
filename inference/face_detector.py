"""OpenCV YuNet with pixel coordinates mapped back to the original input."""
from threading import Lock

import cv2
import numpy as np

from .person_detector import model_path


class FaceDetector:
    def __init__(self, root, cfg):
        self.cfg = dict(cfg["models"]["face"])
        self.lock = Lock()
        self.model = None
        if not self.cfg["enabled"]:
            self.status = "Disabled"
            return
        try:
            path = model_path(root, self.cfg)
            if self.cfg["backend"] != "cpu" or path.suffix != ".onnx":
                self.status = "Invalid"
                return
        except FileNotFoundError:
            self.status = "Missing"
            return
        except (ValueError, OSError):
            self.status = "Invalid"
            return
        try:
            model = cv2.FaceDetectorYN.create(
                str(path), "", (128, 128), self.cfg["confidence"], self.cfg["iou"],
                5000, cv2.dnn.DNN_BACKEND_OPENCV, cv2.dnn.DNN_TARGET_CPU,
            )
            # OpenCV defers validation of the ONNX graph until first inference.
            model.detect(np.zeros((128, 128, 3), dtype=np.uint8))
            self.model = model
            self.status = "Loaded"
        except (cv2.error, AttributeError, RuntimeError):
            self.status = "Loading failed"

    def detect(self, frame):
        if self.model is None:
            return []
        height, width = frame.shape[:2]
        scale = min(1.0, self.cfg["imgsz"] / max(height, width))
        w, h = max(1, round(scale * width)), max(1, round(scale * height))
        image = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA) if scale < 1 else frame
        with self.lock:
            self.model.setInputSize((w, h))
            _, faces = self.model.detect(image)
        if faces is None:
            return []
        results = []
        for face in faces:
            x, y, fw, fh = map(float, face[:4])
            score = float(face[-1])
            x1, y1 = max(0, round(x * width / w)), max(0, round(y * height / h))
            x2, y2 = min(width, round((x + fw) * width / w)), min(height, round((y + fh) * height / h))
            if score >= self.cfg["confidence"] and min(x2 - x1, y2 - y1) >= self.cfg["min_size"]:
                results.append((x1, y1, x2, y2, score))
        return results
