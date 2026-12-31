"""Directional counting on the vault camera using observed bottom-center trajectories."""
from dataclasses import dataclass
from datetime import datetime
from math import hypot, isfinite

from config import default_config
from engines.entrance_engine import contains, iou


def _point(roi, box, shape):
    x1, y1, x2, y2 = map(float, box)
    if not all(map(isfinite, box)) or x2 <= x1 or y2 <= y1:
        return None
    p = (x1 + x2) / (2 * shape[1]), y2 / shape[0]
    if any(contains(polygon, p) for polygon in roi["ignored"]):
        return None
    return p


def in_vault(roi: dict, box: tuple, shape: tuple) -> bool:
    point = _point(roi, box, shape)
    inside = "outside" if roi.get("reverse", False) else "inside"
    return point is not None and contains(roi[inside], point)


@dataclass
class _Track:
    seen: datetime
    previous: tuple
    source: str | None = None
    extreme: float = 0.0
    crossed: bool = False
    confirmations: int = 0
    transition_seen: bool = False

    def arm(self, zone, distance):
        self.source = zone
        self.extreme = distance
        self.confirmations = 0
        self.crossed = False
        self.transition_seen = False


class CrossingEngine:
    def __init__(self, cfg):
        roi = cfg["roi"].get("vault")
        self.roi = roi if (isinstance(roi, dict) and "line" in roi) else default_config()["roi"]["vault"]
        settings = cfg["system"]
        self.loss = settings["track_loss_seconds"]
        self.frames = settings["crossing_frames"]
        self.deadband = settings["hysteresis"]
        self.minimum = settings["min_movement"]
        self.require_body=cfg.get('_phase2',False)
        (self.x, self.y), (x, y) = self.roi["line"]
        self.dx, self.dy = x - self.x, y - self.y
        self.length = hypot(self.dx, self.dy)
        self.reset()

    def reset(self):
        self._tracks = {}
        self._last_frame = None

    def _distance(self, point):
        x, y = point
        return ((y - self.y) * self.dx - (x - self.x) * self.dy) / self.length

    def _inside_segment(self, a, b, d1, d2):
        # Interpolate the point where two consecutive observations straddle the line.
        t = d1 / (d1 - d2)
        x = a[0] + t * (b[0] - a[0])
        y = a[1] + t * (b[1] - a[1])
        u = ((x - self.x) * self.dx + (y - self.y) * self.dy) / self.length**2
        return (0 <= u <= 1 and
                not any(contains(area, (x, y)) for area in self.roi["ignored"]))

    def _advance(self, track, point, body=None):
        before = self._distance(track.previous)
        distance = self._distance(point)
        if track.source:
            if distance * track.extreme > 0:
                track.crossed = False
            elif distance * track.extreme < 0 <= before * track.extreme:
                track.crossed = self._inside_segment(track.previous, point, before, distance)
        track.previous = point
        if track.source and self.roi.get('transition') and contains(self.roi['transition'], point):
            track.transition_seen = True

        inside = contains(self.roi["inside"], point)
        outside = contains(self.roi["outside"], point)
        if inside == outside or abs(distance) <= self.deadband:
            track.confirmations = 0
            return None
        zone = "inside" if inside else "outside"
        if not track.source:
            track.arm(zone, distance)
            return None
        if zone == track.source or track.extreme * distance > 0:
            # A zone edge need not coincide with the line. Preserve the farthest
            # source-side approach until both crossing conditions are satisfied.
            if zone == track.source and track.extreme * distance > 0:
                if abs(distance) > abs(track.extreme):
                    track.extreme = distance
            track.confirmations = 0
            return None

        track.confirmations += 1
        if track.confirmations < self.frames:
            return None
        if not track.crossed:
            # Moving around an endpoint establishes a new origin without counting.
            track.arm(zone, distance)
            return None
        if abs(distance - track.extreme) < self.minimum:
            return None
        if self.roi.get('transition') and not track.transition_seen:
            return None
        if self.require_body and body is not None and not contains(self.roi[zone],body):
            return None
        track.arm(zone, distance)
        return "ENTRY" if inside != self.roi.get("reverse", False) else "EXIT"

    def observe(self, at: datetime, tracks: dict[int, tuple], shape: tuple) -> list[tuple[int, str]]:
        if self._last_frame is not None and at <= self._last_frame:
            return []
        self._tracks = {raw: tr for raw, tr in self._tracks.items()
                        if (at - tr.seen).total_seconds() <= self.loss}
        events = []
        boxes = []
        # Suppress duplicate tracker boxes, preferring a continuous track.
        for raw in sorted(tracks, key=lambda key: (key not in self._tracks, key)):
            box = tracks[raw]
            point = _point(self.roi, box, shape)
            if point is None:
                self._tracks.pop(raw, None)
                continue
            if any(iou(other, box) >= 0.9 for other in boxes):
                continue
            boxes.append(box)
            track = self._tracks.setdefault(raw, _Track(at, point))
            if track.seen != self._last_frame:
                # A short missed detection preserves the origin but breaks the confirmation streak.
                track.confirmations = 0
            track.seen = at
            body=((box[0]+box[2])/(2*shape[1]),(box[1]+.65*(box[3]-box[1]))/shape[0])
            direction = self._advance(track, point,body)
            if direction:
                events.append((raw, direction))
        self._last_frame = at
        return events
