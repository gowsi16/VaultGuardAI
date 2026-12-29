"""Evaluate original-resolution detections and keep one best image per capture."""
from math import ceil, floor, isfinite, log1p

import cv2
import numpy as np

from engines.entrance_engine import iou


def crop(frame, box, padding=0.08):
    """Copy the padded detection without retaining a reference to the camera frame."""
    x1, y1, x2, y2 = box[:4]
    height, width = frame.shape[:2]
    px, py = (x2 - x1) * padding, (y2 - y1) * padding
    left, top = max(0, floor(x1 - px)), max(0, floor(y1 - py))
    right, bottom = min(width, ceil(x2 + px)), min(height, ceil(y2 + py))
    if right <= left or bottom <= top:
        raise ValueError("Empty image region")
    return frame[top:bottom, left:right].copy()


class QualityEngine:
    def __init__(self, cfg, kind):
        self.kind = kind
        self.model = cfg["models"]["id_card" if kind == "card" else "face"]
        self.system = cfg["system"]
        self.max_gap = max(1.0, 2.5 / self.system["inference_fps"])
        self.reset()

    def reset(self):
        self.started = self.last = self.box = self.best = None
        self.rank = -1
        self.frames = 0
        self.best_at = None

    def _quality(self, frame, detection):
        x1, y1, x2, y2, score = detection
        width, height = x2 - x1, y2 - y1
        if (not self.model["enabled"] or not all(map(isfinite, detection)) or
                not self.model["confidence"] <= score <= 1.0 or
                min(width, height) < self.model["min_size"]):
            return None
        # Boundary-clipped boxes and extreme aspect ratios indicate partial views.
        if x1 <= 0 or y1 <= 0 or x2 >= frame.shape[1] or y2 >= frame.shape[0]:
            return None
        aspect = width / height
        low, high = (0.4, 2.5) if self.kind == "card" else (0.5, 1.65)
        if not low <= aspect <= high:
            return None
        region = frame[floor(y1):ceil(y2), floor(x1):ceil(x2)]
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        sharpness = cv2.Laplacian(gray, cv2.CV_32F).var()
        if sharpness < self.system["blur_threshold"]:
            return None
        # A single sharp edge across an otherwise obstructed view can pass a global
        # blur test. Require contrast in at least half the image quadrants.
        if self.system["blur_threshold"] > 0:
            h, w = gray.shape[0] // 2, gray.shape[1] // 2
            if not h or not w:
                return None
            blocks = gray[:2*h, :2*w].reshape(2, h, 2, w)
            if np.count_nonzero(blocks.std(axis=(1, 3)) >= 5) < 2:
                return None
        return score + 0.06 * log1p(float(sharpness)) + 0.04 * log1p(width * height)

    def observe(self, at, frame, detection):
        if self.last is not None and at <= self.last:
            return None
        rank = self._quality(frame, detection) if detection is not None else None
        if rank is None:
            self.reset()
            return None
        box = detection[:4]
        if self.last is not None and ((at - self.last).total_seconds() > self.max_gap
                                      or iou(self.box, box) < 0.35):
            self.reset()
        self.started = self.started or at
        self.last, self.box = at, box
        self.frames += 1
        if rank > self.rank:
            self.rank = rank
            self.best = crop(frame, box)
            self.best_at = at
        if (self.frames >= self.system["capture_frames"] and
                (at - self.started).total_seconds() >= self.system["stable_seconds"]):
            image = self.best
            self.selected_at, self.selected_score = self.best_at, self.rank
            self.reset()
            return image
        return None


class SampleCollector:
    """Three distinct stable samples; best selection never duplicates one source image."""
    def __init__(self, cfg, kind):
        self.quality = QualityEngine(cfg,kind)
        self.samples = []

    def observe(self, at, frame, detection):
        from hashlib import blake2b
        if len(self.samples)>=3:
            return None
        image = self.quality.observe(at,frame,detection)
        if image is None:
            return None
        digest = blake2b(image.tobytes(),digest_size=16).hexdigest()
        stamp = self.quality.selected_at
        if any(s['digest']==digest or s['time']==stamp for s in self.samples):
            return None
        sample = dict(image=image,time=stamp,score=self.quality.selected_score,digest=digest)
        self.samples.append({k:v for k,v in sample.items() if k!='image'})
        return sample
