"""Single owner of the session ledger for one camera pair."""
from copy import deepcopy
from datetime import datetime, timedelta
import logging

from core.alert_manager import alert, check_entry, reconcile
from core.event_manager import record
from core.occupancy_manager import OccupancyManager, inside, occupied, seconds
from core.state_machine import begin, closure, new_person
from core.workflow_manager import instruction, result
from engines.capture_engine import CaptureEngine
from engines.quality_engine import crop
from engines.vault_engine import VaultEngine


class SessionManager:
    def __init__(self, cfg, db, save_image, closed):
        self.cfg, self.settings, self.db = cfg, cfg["system"], db
        self.save_image, self.closed = save_image, closed
        self.vault = VaultEngine(cfg)
        self.captures = CaptureEngine(cfg)
        self.ledger = OccupancyManager(cfg)
        self.visible = self.vault_visible = 0
        self.active = None
        self.ambiguous = False
        self.flash = ""
        self.flash_until = None
        self.last_commit = None
        self.last_time = None
        self.disconnected = set()
        self.s = db.get()
        self.completed = None
        if self.s and not any(c["type"] == "file" for c in cfg["cameras"].values()):
            # A camera tracker cannot survive a process restart. Preserve the ledger only.
            self.s["stays"].clear()
            at = datetime.now().astimezone()
            alert(self.s, at, "Session recovered", "Monitoring interrupted. Check occupancy and evidence.")
            self.s["last_activity"] = at.isoformat()
            self.s["compliance"] = result(self.s)
            db.save(self.s)

    def _message(self, at, message):
        self.flash = message
        self.flash_until = at + timedelta(seconds=1.6)

    def _start(self, at, exception=False):
        self.s = begin(self.db.next_id(at), at, self.settings, exception)
        self.completed = None
        self.flash_until = None
        record(self.s, at, "Session created")
        if exception:
            alert(self.s, at, "Crossing without entrance confirmation",
                  "Exception session. Review the vault camera and counts.")
        for name in sorted(self.disconnected):
            alert(self.s, at, f"{name.title()} monitoring unavailable", once="offline-" + name)

    def _evidence(self, at, stem, frame):
        try:
            path = self.save_image(self.s["id"], stem, frame)
            if not path:
                raise OSError
            return str(path)
        except Exception as exc:
            logging.error("Evidence write failure (%s)", type(exc).__name__)
            alert(self.s, at, "Evidence storage failure", "Check free space and permissions.", once="storage")
            return ""

    def _arrival(self, obs):
        at = obs.time
        self.visible = len(obs.tracks)
        if not self.s and obs.confirmed:
            self._start(at)
        if not self.s:
            return
        s = self.s
        if self.visible:
            s["last_activity"] = at.isoformat()
        people = {p["id"]: p for p in s["persons"]}
        for pid, box in obs.confirmed.items():
            if pid not in people:
                p = new_person(pid, at)
                people[pid] = p
                s["persons"].append(p)
                p["person_path"] = self._evidence(at, pid + "_person", crop(obs.frame, box))
                record(s, at, f"Person {pid[1:]} detected", person=pid, evidence=p["person_path"])
                n = len(people)
                self._message(at, {1: "One person detected.", 2: "Two persons detected."}.get(
                    n, f"{n} persons detected."))
        self.active, images, self.ambiguous = self.captures.observe(
            at, obs.frame, obs.confirmed, obs.tracks, s["persons"], obs.cards, obs.faces)
        if not self.active:
            return
        p = people[self.active]
        for kind, image in images.items():
            path = self._evidence(at, f"{self.active}_{kind}", image)
            if path:
                p[kind + "_path"] = path
                p[kind + "_time"] = at.isoformat()
                title = "ID card" if kind == "card" else "face"
                record(s, at, f"Person {self.active[1:]} {title} captured", person=self.active, evidence=path)
                p["status"] = "IN PROGRESS"
                self.flash_until = None
        if p["face_path"] and p["card_path"]:
            p["status"] = "DONE"
            self._message(at, f"Person {self.active[1:]} capture completed successfully.")
            record(s, at, f"Person {self.active[1:]} capture complete", person=self.active)

    def _cross(self, obs, track, direction):
        at, s = obs.time, self.s
        item = self.ledger.cross(s, at, track, direction)
        direction = item["direction"]
        number = len(s["crossings"]) + 1
        path = self._evidence(at, f"crossing_{number:04d}", obs.frame)
        title = {"ENTRY": "Person entered", "EXIT": "Person exited", "UNMATCHED EXIT": "Unmatched exit"}
        event = record(s, at, title[direction], "ALERT" if direction == "UNMATCHED EXIT" else "DONE",
                       person=f"V{track}", evidence=path, remarks=f"{item['occupancy']} inside")
        item.update(id=event["id"], session_id=s["id"], evidence=path)
        s["crossings"].append(item)
        s["last_activity"] = at.isoformat()
        if direction == "UNMATCHED EXIT":
            alert(s, at, "Exit exceeds confirmed entries", "Occupancy remains zero.")
            self._message(at, "Unmatched exit. Review required.")
        elif direction == "ENTRY":
            self.vault.empty_since = None
            check_entry(s, at)
            if s["entries"] < len(s["persons"]) or not s["persons"]:
                self.flash_until = None
            elif s["entries"] > len(s["persons"]):
                self._message(at, "Additional person detected. Review required.")
            else:
                self._message(at, "One person entered the vault." if s["entries"] == 1
                              else f"{s['entries']} persons entered the vault.")
        else:
            n = inside(s)
            if not n:
                self._message(at, "All persons exited. Verifying vault occupancy.")
            else:
                remaining = "One person" if n == 1 else f"{n} persons"
                self._message(at, f"One person exited. {remaining} remaining inside.")
        if not item["reliable"] and direction != "UNMATCHED EXIT":
            alert(s, at, "Individual stay uncertain", "Vault tracking continuity lost.", once="continuity")

    def _room(self, obs):
        at = obs.time
        self.vault_visible = len(obs.tracks)
        crossings, door, clear = self.vault.observe(obs)
        if crossings and not self.s:
            self._start(at, exception=True)
        s = self.s
        if not s:
            return
        if door:
            record(s, at, "Vault door opened" if door == "open" else "Vault door closed")
        if self.ledger.continuity(s, at, obs.tracks):
            alert(s, at, "Individual stay uncertain", "Vault track lost. Count preserved.", once="continuity")
        # Process inward movements first so simultaneous opposite events cannot underflow.
        for track, direction in sorted(crossings, key=lambda item: item[1] != "ENTRY"):
            self._cross(obs, track, direction)
        empty = self.vault.empty_confirmed(at, clear and inside(s) == 0 and bool(s["entries"]))
        disposition = closure(s, at, empty if s["entries"] else clear, self.settings)
        if disposition:
            self._finish(at, disposition)

    def _finish(self, at, status):
        s = self.s
        reconcile(s, at, self.settings["remaining_seconds"], final=True)
        if status == "COMPLETED":
            record(s, at, "Empty vault confirmed")
        else:
            record(s, at, "Vault entry", "SKIPPED", remarks="Inactivity timeout")
        for p in s["persons"]:
            for kind, name in (("card", "ID card"), ("face", "Face")):
                if not p[kind + "_path"]:
                    p["status"] = "SKIPPED"
                    record(s, at, f"{p['id']} {name} capture", "SKIPPED", person=p["id"])
        s.update(status=status, end=at.isoformat(), duration=seconds(s["start"], at))
        s["compliance"] = result(s)
        record(s, at, "Session closed", remarks=s["compliance"])
        self.db.save(s)
        self.completed, self.s = s, None
        self.closed(s["id"])
        self.vault.reset()
        self.captures.reset()
        self.ledger.reset()
        self.active = None
        self.ambiguous = False
        self.flash_until = None

    def disconnect(self, name, at):
        if name in self.disconnected:
            return
        self.disconnected.add(name)
        if name == "vault":
            self.vault.reset()
            self.vault_visible = 0
            self.ledger.reset()
            if self.s:
                self.s["stays"].clear()
        else:
            self.visible = 0
            self.active, self.ambiguous = None, False
            self.captures.reset()
        if self.s:
            alert(self.s, at, f"{name.title()} monitoring interrupted", "Camera or detector unavailable.")
            self.s["compliance"] = result(self.s)
            self.db.save(self.s)

    def interrupt_replay(self):
        """A truncated recording cannot establish a completed session or an exit time."""
        s = self.s
        at = self.last_time or datetime.fromisoformat(s.get("observed_at", s["events"][-1]["time"]))
        alert(s, at, "Recording ended during activity", "Exit and vacancy could not be confirmed.")
        s.update(status="INTERRUPTED", end=at.isoformat(), duration=seconds(s["start"], at),
                 occupied=occupied(s, at), occupied_since=None, compliance="REVIEW REQUIRED")
        self.db.save(s)
        self.completed, self.s = s, None
        self.closed(s["id"])

    def process(self, batch):
        now = max(obs.time for obs in batch.values())
        self.last_time = now
        self.completed = None
        before = len(self.s["events"]) if self.s else -1
        # The most recent USB frames can have distinct acquisition times. Never count
        # a capture from a later frame as evidence that was present at entry.
        for name, obs in sorted(batch.items(), key=lambda item: (item[1].time, item[0] != "entrance")):
            if self.completed:
                # Discard old-session labels. A continuing arrival will be confirmed
                # from fresh frames after the tracker reset.
                break
            if not obs.valid:
                self.disconnect(name, obs.time)
                continue
            if name in self.disconnected:
                self.disconnected.remove(name)
                if self.s:
                    record(self.s, obs.time, f"{name.title()} monitoring restored")
            if name == "entrance":
                self._arrival(obs)
            else:
                self._room(obs)
        if self.s:
            self.s["observed_at"] = now.isoformat()
            reconcile(self.s, now, self.settings["remaining_seconds"])
            self.s["compliance"] = result(self.s)
            if (len(self.s["events"]) != before or self.last_commit is None
                    or (now - self.last_commit).total_seconds() >= 5):
                self.db.save(self.s)
                self.last_commit = now
        return self.snapshot(now)

    def snapshot(self, now):
        s = self.s or self.completed
        message, phase = instruction(s, self.visible, self.active, self.ambiguous)
        if self.s and not self.ambiguous and self.flash_until and self.flash_until > now:
            message = self.flash
        return dict(session=deepcopy(s), visible=self.visible, vault_visible=self.vault_visible,
                    instruction=message, workflow=phase,
                    stays={key: seconds(at, now) for key, at in s["stays"].items()} if self.s else {},
                    duration=seconds(s["start"], now) if s else 0,
                    occupied=occupied(s, now) if s else 0)
