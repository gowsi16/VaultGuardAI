"""Debounced doorway observations and fresh empty-room confirmation."""
from config import default_config
from engines.crossing_engine import CrossingEngine, in_vault


class VaultEngine:
    def __init__(self, cfg):
        roi = cfg["roi"].get("vault")
        self.roi = roi if (isinstance(roi, dict) and "line" in roi) else default_config()["roi"]["vault"]
        self.crossings = CrossingEngine(cfg)
        self.required = cfg["system"]["empty_seconds"]
        self.max_gap = max(1.0, 2.5 / cfg["system"]["inference_fps"])
        self.reset()

    def reset(self):
        self.crossings.reset()
        self.empty_since = None
        self.last_frame = None
        self.door = self.candidate = None
        self.count = 0

    def observe(self, obs):
        at, shape = obs.time, obs.frame.shape
        if self.last_frame is None or (at - self.last_frame).total_seconds() > self.max_gap:
            self.empty_since = None
            self.count = 0
        self.last_frame = at
        changed = None
        if self.candidate != obs.door:
            self.candidate = obs.door
            self.count = 0
        if self.candidate:
            self.count += 1
            if self.count >= 2 and self.candidate != self.door:
                self.door = changed = self.candidate
        crossings = self.crossings.observe(at, obs.tracks, shape)
        # A new detection can precede ByteTrack confirmation by a frame or more.
        clear = not any(in_vault(self.roi, box[:4], shape)
                        for box in (*obs.tracks.values(), *obs.detections))
        return crossings, changed, clear

    def empty_confirmed(self, at, eligible):
        if not eligible:
            self.empty_since = None
            return False
        self.empty_since = self.empty_since or at
        return (at - self.empty_since).total_seconds() >= self.required
