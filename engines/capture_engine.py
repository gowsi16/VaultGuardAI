"""Assign one presentation at a time using geometry within the entrance view."""
from datetime import datetime
from math import isfinite

from config import default_config
from engines.entrance_engine import center, contains
from engines.quality_engine import QualityEngine


def _coverage(box, region):
    """Fraction of the candidate image within a proposed owner's region."""
    x1, y1, x2, y2 = box[:4]
    width = max(0, min(x2, region[2]) - max(x1, region[0]))
    height = max(0, min(y2, region[3]) - max(y1, region[1]))
    return width * height / ((x2 - x1) * (y2 - y1))


def _head(person):
    x1, y1, x2, y2 = person
    return x1, y1, x2, y1 + (y2 - y1) * 0.43


def _accepted(detections, threshold):
    return [d for d in detections if len(d) == 5 and all(map(isfinite, d))
            and d[2] > d[0] and d[3] > d[1] and threshold <= d[4] <= 1]


class CaptureEngine:
    def __init__(self, cfg):
        self.roi = cfg["roi"].get("entrance") or default_config()["roi"]["entrance"]
        self.quality = {kind: QualityEngine(cfg, kind) for kind in ("card", "face")}
        self.reset()

    def reset(self):
        self.active = None
        for engine in self.quality.values():
            engine.reset()

    def _presenting(self, box, shape):
        point = center(box[:4], shape)
        return (contains(self.roi["presentation"], point)
                and not any(contains(poly, point) for poly in self.roi["ignored"]))

    def _choose(self, confirmed, persons, shape):
        candidates = {p["id"]: p for p in persons
                      if p["id"] in confirmed and not (p.get("card_path") and p.get("face_path"))
                      and self._presenting(confirmed[p["id"]], shape)}
        if self.active not in candidates:
            self.reset()
            self.active = next(iter(candidates), None)
        return candidates.get(self.active)

    def _card(self, detections, owner, others, shape):
        valid = []
        for card in detections:
            if not self._presenting(card, shape) or _coverage(card, owner) < 0.3:
                continue
            if any(_coverage(card, other) >= 0.3 for other in others):
                return None, True
            if _coverage(card, owner) >= 0.7:
                valid.append(card)
        return (valid[0], False) if len(valid) == 1 else (None, len(valid) > 1)

    def _face(self, detections, cards, owner, others, shape):
        valid = []
        for face in detections:
            if _coverage(face, _head(owner)) < 0.7:
                continue
            if any(contains(poly, center(face[:4], shape)) for poly in self.roi["ignored"]):
                continue
            if any(_coverage(face, card) >= 0.25 for card in cards):
                continue
            if any(_coverage(face, _head(other)) >= 0.3 for other in others):
                continue
            valid.append(face)
        return valid[0] if len(valid) == 1 else None

    def observe(self, at: datetime, frame, confirmed: dict, visible: dict, persons: list,
                cards: list, faces: list):
        person = self._choose(confirmed, persons, frame.shape)
        if person is None:
            return None, {}, False
        owner = tuple(confirmed[self.active])
        others = [tuple(box) for box in visible.values() if tuple(box) != owner]
        cards = _accepted(cards, self.quality["card"].model["confidence"])
        faces = _accepted(faces, self.quality["face"].model["confidence"])
        card, ambiguous = ((None, False) if person.get("card_path") else
                           self._card(cards, owner, others, frame.shape))
        face = self._face(faces, cards, owner, others, frame.shape)
        images = {}
        for kind, detection in (("card", card), ("face", face)):
            if person.get(f"{kind}_path"):
                self.quality[kind].reset()
                continue
            image = self.quality[kind].observe(at, frame, detection)
            if image is not None:
                images[kind] = image
        return self.active, images, ambiguous
