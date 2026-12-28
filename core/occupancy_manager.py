"""Occupancy is a ledger of confirmed crossings. A lost track never removes an entry."""
from datetime import datetime


def seconds(start, at):
    return max(0.0, (at - datetime.fromisoformat(start)).total_seconds()) if start else 0.0


def inside(s):
    return s["entries"] - s["exits"]


def occupied(s, at):
    return s["occupied"] + seconds(s["occupied_since"], at)


class OccupancyManager:
    def __init__(self, cfg):
        self.loss = cfg["system"]["track_loss_seconds"]
        self.last_seen = {}

    def reset(self):
        self.last_seen.clear()

    def continuity(self, s, at, tracks):
        """Invalidate stale stays even if the same raw ID returns after a long gap."""
        lost = []
        for key in list(s["stays"]):
            last = self.last_seen.get(key)
            if last is None or (at - last).total_seconds() > self.loss:
                lost.append(int(key))
                del s["stays"][key]
                self.last_seen.pop(key, None)
            elif int(key) in tracks:
                self.last_seen[key] = at
        return lost

    def cross(self, s, at, track, direction):
        key = str(track)
        stay = None
        if direction == "ENTRY":
            if not inside(s):
                s["occupied_since"] = at.isoformat()
            s["entries"] += 1
            if key in s["stays"]:
                # The same track reported a second entry without an intervening exit.
                s["stays"].pop(key)
                self.last_seen.pop(key, None)
                reliable = False
            else:
                s["stays"][key] = at.isoformat()
                self.last_seen[key] = at
                reliable = True
        elif direction == "EXIT" and inside(s) > 0:
            s["exits"] += 1
            start = s["stays"].pop(key, None)
            last = self.last_seen.pop(key, None)
            reliable = start is not None and last is not None and (at - last).total_seconds() <= self.loss
            if reliable:
                stay = seconds(start, at)
            elif len(s["stays"]) > inside(s):
                # The unmatched track might be any of the remaining open tracks.
                s["stays"].clear()
                self.reset()
            if not inside(s):
                s["occupied"] = occupied(s, at)
                s["occupied_since"] = None
                s["stays"].clear()
                self.reset()
        elif direction == "EXIT":
            direction = "UNMATCHED EXIT"
            reliable = False
        else:
            raise ValueError("Unexpected crossing direction")
        return dict(direction=direction, track=track, time=at.isoformat(), occupancy=inside(s),
                    stay=stay, reliable=reliable)
