"""Drive real capture, crossing, persistence and SOP logic with isolated frame observations."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from config import default_config
from core.session_manager import SessionManager
from database.database_manager import Database
from inference.inference_worker import Observation

FRAME = np.random.default_rng(12).integers(0, 256, (500, 800, 3), dtype=np.uint8)
ARRIVALS = {"P1": (140, 40, 420, 490), "P2": (445, 40, 710, 490)}
CARDS = [(225, 255, 345, 325, .91), (490, 255, 610, 325, .93)]
FACES = [(230, 55, 320, 165, .96), (505, 50, 595, 160, .95)]
OUTSIDE = {41: (140, 15, 225, 170), 97: (460, 15, 545, 170)}
INSIDE = {41: (140, 185, 225, 360), 97: (460, 185, 545, 360)}


class Pair:
    def __init__(self, folder):
        self.cfg = default_config()
        self.cfg["system"].update(empty_seconds=1.0, inactivity_seconds=3.0, remaining_seconds=1.0)
        self.at = datetime(2026, 12, 24, 10, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        self.images = {}
        self.closed = []
        self.db = Database(folder)
        self.restart()

    def save(self, sid, stem, image):
        path = f"sessions/{sid}/{stem}.jpg"
        assert image.size > 0 and path not in self.images
        self.images[path] = image.shape
        return path

    def restart(self):
        self.manager = SessionManager(self.cfg, self.db, self.save, self.closed.append)

    @property
    def session(self):
        return self.manager.s

    def step(self, vault=None, *, people=0, cards=False, faces=False, unconfirmed=False,
             valid=True, detections=(), door=None):
        self.at += timedelta(milliseconds=200)
        labels = dict(list(ARRIVALS.items())[:people])
        return self.manager.process({
            "entrance": Observation(self.at, FRAME, tracks=dict(enumerate(labels.values(), 11)),
                                    confirmed={} if unconfirmed else labels,
                                    cards=CARDS[:people] if cards else [], faces=FACES[:people] if faces else []),
            "vault": Observation(self.at, FRAME, tracks=vault or {}, valid=valid, door=door,
                                 detections=list(detections)),
        })

    def repeat(self, n, *args, **kwargs):
        for _ in range(n):
            state = self.step(*args, **kwargs)
        return state

    def present(self, count=1, **options):
        options = {"cards": True, "faces": True, **options}
        self.repeat(count * 3 + 1, people=count, **options)
        return self.session["id"]

    def enter(self, *ids):
        self.step({i: OUTSIDE[i] for i in ids})
        return self.repeat(2, {i: INSIDE[i] for i in ids})

    def leave(self, *ids):
        return self.repeat(2, {i: OUTSIDE[i] for i in ids})

    def finish(self, sid):
        self.repeat(6)
        assert self.session is None
        assert self.closed.count(sid) == 1
        record = self.db.get(sid)
        assert record["status"] == "COMPLETED" and record["end"]
        return record


@pytest.fixture
def pair(tmp_path):
    return Pair(tmp_path)


def test_automatic_arrival_and_consecutive_sessions(pair):
    assert pair.step()["workflow"] == "SYSTEM READY"
    assert not pair.step(people=1, unconfirmed=True)["session"]
    for index in (1, 2):
        sid = pair.present()
        assert sid == f"VLT-20261224-{index:04d}"
        assert pair.session["persons"][0]["id"] == "P1"
        assert pair.session["persons"][0]["status"] == "DONE"
        pair.enter(41)
        pair.leave(41)
        pair.repeat(4)
        assert pair.session["status"] == "ACTIVE"
        result = pair.finish(sid)
        assert result["compliance"] == "COMPLIANT"
        assert result["occupied"] == pytest.approx(0.4)
        assert result["crossings"][-1]["stay"] == pytest.approx(0.4)
        assert all(c["evidence"] in pair.images for c in result["crossings"])
        assert all(datetime.fromisoformat(e["time"]).tzinfo for e in result["events"])
    assert len(pair.db.history()) == 2 and pair.db.get() is None


def test_later_candidate_same_session_partial_exit_and_sql_records(pair):
    sid = pair.present()
    assert pair.present(2) == sid
    assert [p["id"] for p in pair.session["persons"]] == ["P1", "P2"]
    assert all(p["status"] == "DONE" for p in pair.session["persons"])
    pair.enter(41, 97)
    state = pair.leave(41)
    assert state["session"]["entries"] == 2 and state["session"]["exits"] == 1
    assert state["stays"] == {"97": pytest.approx(0.4)}
    assert "remaining" in state["instruction"].lower()
    pair.repeat(4, {97: INSIDE[97]})
    pair.leave(97)
    result = pair.finish(sid)
    assert result["compliance"] == "COMPLIANT"
    assert [e["occupancy"] for e in result["crossings"]] == [1, 2, 1, 0]
    assert all(e["track"] in (41, 97) for e in result["crossings"])
    assert not result["alerts"]
    with pair.db.connect() as conn:
        for table, count in (("sessions", 1), ("persons", 2), ("captures", 4),
                             ("entry_exit_events", 4), ("sop_events", len(result["events"]))):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == count


@pytest.mark.parametrize("missing, expected", [("cards", "ID CARD"), ("faces", "FACE")])
def test_entry_while_evidence_pending(pair, missing, expected):
    sid = pair.present(**{missing: False})
    person = pair.session["persons"][0]
    assert not person[missing[:-1] + "_path"]
    pair.enter(41)
    assert pair.session["entries"] == 1
    assert any(e["name"] == f"{expected} CAPTURE MISSED" for e in pair.session["alerts"])
    pair.leave(41)
    assert pair.finish(sid)["compliance"] == "NON-COMPLIANT"


def test_exception_session_without_arrival(pair):
    pair.enter(41)
    sid = pair.session["id"]
    assert pair.session["exception"] and pair.session["alerts"]
    assert not pair.session["persons"]
    pair.leave(41)
    assert pair.finish(sid)["compliance"] == "REVIEW REQUIRED"


def test_immediate_additional_person_alert(pair):
    sid = pair.present()
    pair.enter(41, 97)
    assert any(a["name"] == "ADDITIONAL PERSON DETECTED" for a in pair.session["alerts"])
    pair.leave(41, 97)
    assert pair.finish(sid)["compliance"] == "NON-COMPLIANT"


def test_remaining_person_timeout(pair):
    pair.cfg["system"]["remaining_seconds"] = 2.0
    sid = pair.present(2)
    pair.enter(41)
    state = pair.repeat(9, {41: INSIDE[41]})  # Let the brief arrival message finish.
    assert "waiting" in state["instruction"].lower() and not pair.session["alerts"]
    pair.repeat(6, {41: INSIDE[41]})
    assert sum(a["name"] == "Entrance and vault counts differ" for a in pair.session["alerts"]) == 1
    pair.leave(41)
    assert pair.finish(sid)["compliance"] == "NON-COMPLIANT"


@pytest.mark.parametrize("interrupted, compliance", [(False, "NOT APPLICABLE"), (True, "REVIEW REQUIRED")])
def test_no_entry_requires_inactivity_and_fresh_vault_frames(pair, interrupted, compliance):
    sid = pair.present()
    pair.repeat(18, people=1)
    assert pair.session is not None
    pair.repeat(10)
    assert pair.session is not None
    if interrupted:
        pair.repeat(12, valid=False)
        assert pair.session is not None
    pair.repeat(8)
    result = pair.db.get(sid)
    assert pair.closed == [sid]
    assert result["status"] == "NO ENTRY" and result["compliance"] == compliance


def test_unmatched_exit_never_reduces_occupancy_below_zero(pair):
    pair.step({41: INSIDE[41]})
    pair.leave(41)
    assert pair.session["exception"]
    assert pair.session["entries"] == pair.session["exits"] == 0
    assert pair.session["crossings"][-1]["direction"] == "UNMATCHED EXIT"
    assert any(e["name"] == "Exit exceeds confirmed entries" for e in pair.session["alerts"])


def test_door_changes_debounced_and_saved(pair):
    sid = pair.present()
    pair.step(door="closed")
    pair.repeat(3, door="open")
    pair.repeat(2, door="closed")
    messages = [e["name"] for e in pair.db.get(sid)["events"] if "door" in e["name"]]
    assert messages == ["Vault door opened", "Vault door closed"]


def test_reentry_cancels_verification(pair):
    sid = pair.present()
    pair.enter(41)
    pair.leave(41)
    pair.repeat(2)
    pair.enter(97)
    pair.repeat(6, {97: INSIDE[97]})
    assert pair.session["id"] == sid and not pair.closed
    assert pair.session["entries"] == 2 and pair.session["exits"] == 1
    pair.leave(97)
    final = pair.finish(sid)
    assert final["exits"] == 2
    assert final["occupied"] == pytest.approx(sum(c["stay"] or 0 for c in final["crossings"]))


def test_disconnect_and_untracked_detection_restart_empty_timer(pair):
    sid = pair.present()
    pair.enter(41)
    pair.leave(41)
    pair.repeat(3)
    pair.manager.disconnect("vault", pair.at)
    pair.repeat(4)
    assert pair.session is not None
    pair.step(detections=[(*INSIDE[41], .9)])
    pair.repeat(4)
    assert pair.session is not None
    pair.finish(sid)


def test_recovery_preserves_session_and_loses_individual_continuity(pair):
    sid = pair.present()
    pair.enter(41)
    original = [e["id"] for e in pair.db.get()["events"]]
    pair.restart()
    assert pair.session["id"] == sid and pair.session["entries"] == 1
    assert [e["id"] for e in pair.session["events"]][:len(original)] == original
    pair.repeat(14)
    assert pair.session["exits"] == 0 and not pair.closed
    pair.step({41: INSIDE[41]})
    pair.leave(41)
    final = pair.finish(sid)
    assert final["crossings"][-1]["stay"] is None
    assert final["compliance"] == "REVIEW REQUIRED"
    assert len({e["id"] for e in final["events"]}) == len(final["events"])
