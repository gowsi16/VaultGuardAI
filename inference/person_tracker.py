"""Separate ByteTrack state for each camera. Track IDs are local observations."""
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import numpy as np

from .person_detector import offline_environment


class PersonTracker:
    def __init__(self, cfg):
        offline_environment(Path(__file__).resolve().parents[1])
        from ultralytics.engine.results import Boxes
        from ultralytics.trackers.byte_tracker import BYTETracker

        class IsolatedTracker(BYTETracker):
            @staticmethod
            def reset_id():
                # The library's ID counter is process-wide. A reset here would
                # recycle IDs used by tracks that are active on the other camera.
                return

        self.boxes = Boxes
        settings = cfg["system"]
        keys = ("track_low_thresh", "track_high_thresh", "new_track_thresh", "match_thresh", "track_buffer")
        params = SimpleNamespace(**{k: settings[k] for k in keys}, fuse_score=True)
        self.lock = Lock()
        self.trackers = {name: IsolatedTracker(params) for name in cfg['cameras']}

    def reset(self, name=None):
        with self.lock:
            for tracker in ([self.trackers[name]] if name else self.trackers.values()):
                tracker.reset()

    def update(self, name, detections, shape):
        # Boxes requires [x1, y1, x2, y2, confidence, class], even for zero detections.
        height, width = shape[:2]
        boxes = np.zeros((len(detections), 6), dtype=np.float32)
        if detections:
            boxes[:, :5] = detections
        with self.lock:
            tracks = self.trackers[name].update(self.boxes(boxes, (height, width)))
        visible = {}
        for x1, y1, x2, y2, track, *_ in tracks:
            left, top = max(0, round(x1)), max(0, round(y1))
            right, bottom = min(width, round(x2)), min(height, round(y2))
            if right > left and bottom > top:
                visible[int(track)] = (left, top, right, bottom)
        return visible
