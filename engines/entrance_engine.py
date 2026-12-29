"""Transient, entrance-only associations. No image descriptors or biometric identity."""
from dataclasses import dataclass
from datetime import datetime
from math import dist, isfinite

import cv2
import numpy as np

from config import default_config


def contains(polygon, point):
    """A point on the boundary is inside, including the edge of an ignored area."""
    contour = np.asarray(polygon, dtype=np.float32)
    return cv2.pointPolygonTest(contour, tuple(map(float, point)), False) >= 0


def center(box, shape):
    x1, y1, x2, y2 = box
    return ((x1 + x2) / (2 * shape[1]), (y1 + y2) / (2 * shape[0]))


def iou(a, b):
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    area = width * height
    total = ((a[2] - a[0]) * (a[3] - a[1]) +
             (b[2] - b[0]) * (b[3] - b[1]))
    return area / (total - area)


@dataclass
class _Candidate:
    last_box: tuple
    last_seen: datetime
    dwell: float = 0.0
    label: str | None = None


class EntranceEngine:
    def __init__(self, cfg):
        self.roi = cfg["roi"].get("entrance") or default_config()["roi"]["entrance"]
        self.confirm = cfg["system"]["confirmation_seconds"]
        self.loss = cfg["system"]["track_loss_seconds"]
        self.miss_tolerance = min(self.loss, max(0.4, 2.5 / cfg["system"]["inference_fps"]))
        self.reset()

    def reset(self, count=0):
        self.count = count
        self.visible = {}
        self._tracks = {}
        self._last_frame = None

    def _inside(self, box, shape):
        if not all(map(isfinite, box)) or box[2] <= box[0] or box[3] <= box[1]:
            return False
        point = center(box, shape)
        return (contains(self.roi["entrance"], point) and
                not any(contains(p, point) for p in self.roi["ignored"]))

    def _associate(self, normalized):
        # Reserve continuous ByteTrack IDs before proposing short geometric bridges.
        assigned = {}
        options = []
        for raw, box in normalized.items():
            if raw in self._tracks:
                last = self._tracks[raw].last_box
                if dist(center(box, (1, 1)), center(last, (1, 1))) <= 0.4 or iou(box, last):
                    assigned[raw] = raw
                    continue
            for old, candidate in self._tracks.items():
                overlap = iou(box, candidate.last_box)
                if overlap >= 0.22:
                    options.append((overlap, raw, old))
        taken = set(assigned.values())
        for _, raw, old in sorted(options, reverse=True):
            if raw not in assigned and old not in taken:
                assigned[raw] = old
                taken.add(old)
        return assigned

    def observe(self, at: datetime, tracks: dict[int, tuple], shape: tuple) -> dict[str, tuple]:
        if self._last_frame is not None and at < self._last_frame:
            return {}
        self._tracks = {key: person for key, person in self._tracks.items()
                        if (at - person.last_seen).total_seconds() <= self.loss}
        self.visible = {}
        normalized = {}
        # Prefer the established ID when two tracker boxes are nearly identical.
        for raw in sorted(tracks, key=lambda key: (key not in self._tracks, key)):
            box = tuple(tracks[raw])
            if not self._inside(box, shape):
                continue
            norm = tuple(float(v) / shape[1 - i % 2] for i, v in enumerate(box))
            if any(iou(other, norm) >= 0.9 for other in normalized.values()):
                continue
            self.visible[raw] = box
            normalized[raw] = norm

        assigned = self._associate(normalized)
        previous = self._tracks.copy()
        for old in assigned.values():
            del self._tracks[old]
        result = {}
        for raw, box in normalized.items():
            person = previous[assigned[raw]] if raw in assigned else _Candidate(box, at)
            delta = (at - person.last_seen).total_seconds()
            if person.last_seen == self._last_frame:
                person.dwell += delta
            elif delta > self.miss_tolerance:
                person.dwell = 0.0
            # A brief missed frame pauses confirmation without contributing dwell time.
            person.last_seen = at
            person.last_box = box
            self._tracks[raw] = person
            if not person.label and person.dwell + 1e-9 >= self.confirm:
                self.count += 1
                person.label = f"P{self.count}"
            if person.label:
                result[person.label] = self.visible[raw]
        self._last_frame = at
        return result
