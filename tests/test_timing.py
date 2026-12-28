"""Check acquisition-time ordering and the exact boundary of vacancy confirmation."""
from datetime import datetime, timedelta

import pytest

from inference.inference_worker import Observation
from tests.test_sessions import ARRIVALS, CARDS, FACES, FRAME, INSIDE, OUTSIDE, Pair


@pytest.mark.parametrize("delay_ms, result", [(35, "NON-COMPLIANT"), (0, "COMPLIANT")])
def test_final_capture_and_entry_in_one_batch(tmp_path, delay_ms, result):
    pair = Pair(tmp_path)
    pair.step({41: OUTSIDE[41]}, people=1, cards=True, faces=True)
    pair.step({41: INSIDE[41]}, people=1, cards=True, faces=True)
    sid = pair.session["id"]
    assert pair.session["entries"] == 0
    assert pair.session["persons"][0]["status"] == "PENDING"

    # The third capture sample and second inside sample both reach confirmation.
    crossing = pair.at + timedelta(milliseconds=200)
    pair.at = crossing + timedelta(milliseconds=delay_ms)
    entrance = Observation(pair.at, FRAME, tracks={11: ARRIVALS["P1"]},
                           confirmed={"P1": ARRIVALS["P1"]}, cards=CARDS[:1], faces=FACES[:1])
    vault = Observation(crossing, FRAME, tracks={41: INSIDE[41]})
    # Insert the observations in the opposite order to the intended processing order.
    batch = {"entrance": entrance, "vault": vault} if delay_ms else {"vault": vault, "entrance": entrance}
    pair.manager.process(batch)
    saved = pair.db.get(sid)
    assert saved["crossings"][0]["time"] == crossing.isoformat()
    person = saved["persons"][0]
    assert person["status"] == "DONE"
    assert person["card_time"] == person["face_time"] == pair.at.isoformat()
    events = [datetime.fromisoformat(e["time"]) for e in saved["events"]]
    assert events == sorted(events)
    if delay_ms:
        assert saved["compliance"] == result
        assert {a["name"] for a in saved["alerts"]} == {"ID CARD CAPTURE MISSED", "FACE CAPTURE MISSED"}
    else:
        assert not saved["alerts"]
    pair.leave(41)
    assert pair.finish(sid)["compliance"] == result


@pytest.mark.parametrize("tracked", [True, False])
def test_new_person_inside_at_vacancy_deadline_resets_confirmation(tmp_path, tracked):
    pair = Pair(tmp_path)
    sid = pair.present()
    pair.enter(41)
    pair.leave(41)
    pair.repeat(4)  # The next sample falls exactly one second after the final exit.
    if tracked:
        pair.step({97: INSIDE[97]})
    else:
        pair.step(detections=[(*INSIDE[97], .95)])
    assert not pair.closed and pair.session["id"] == sid
    assert pair.session["entries"] == pair.session["exits"] == 1
    pair.repeat(5)  # Only 0.8 s since the first fresh, clear observation.
    assert not pair.closed and pair.db.get()["status"] == "ACTIVE"
    pair.step()
    assert pair.closed == [sid] and pair.db.get(sid)["status"] == "COMPLETED"
