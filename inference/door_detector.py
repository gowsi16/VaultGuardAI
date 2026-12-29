"""Optional two-class door state observation in the calibrated vault ROI."""
import cv2
import numpy as np

from config import default_config
from .person_detector import YoloDetector


class DoorDetector(YoloDetector):
    key = "door"
    labels = {
        "open": "open", "dooropen": "open", "opendoor": "open",
        "closed": "closed", "doorclosed": "closed", "closeddoor": "closed",
    }

    def __init__(self, root, cfg):
        super().__init__(root, cfg)
        if self.model is not None and set(self.classes.values()) != {"open", "closed"}:
            self.status = "Invalid"
            self.model = None
        roi = cfg["roi"].get("vault")
        if not isinstance(roi, dict) or "door" not in roi:
            roi = default_config()["roi"]["vault"]
        self.polygon = np.asarray(roi["door"], dtype=np.float32)
        self.ignored = [np.asarray(region, dtype=np.float32) for region in roi.get("ignored", [])]

    def detect(self, frame):
        if self.model is None:
            return None
        height, width = frame.shape[:2]
        pixels = self.polygon * (width, height)
        left, top = np.floor(pixels.min(axis=0)).astype(int)
        right, bottom = np.ceil(pixels.max(axis=0)).astype(int)
        states = set()
        for x1, y1, x2, y2, _, state in self.labeled(frame[top:bottom, left:right]):
            center = (float((left + (x1 + x2) / 2) / width),
                      float((top + (y1 + y2) / 2) / height))
            if cv2.pointPolygonTest(self.polygon, center, False) < 0:
                continue
            if not any(cv2.pointPolygonTest(region, center, False) >= 0 for region in self.ignored):
                states.add(state)
        return states.pop() if len(states) == 1 else None
