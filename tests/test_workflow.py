import pytest

from core.workflow_manager import instruction, result


def session(count=1, **values):
    s = {"status": "ACTIVE", "entries": 0, "exits": 0,
         "persons": [{"id": f"P{i + 1}", "card_path": "card.jpg", "face_path": "face.jpg"}
                     for i in range(count)]}
    s.update(values)
    return s


def test_ready_and_confirmation():
    assert instruction(None, 0, None, False) == ("WAITING FOR PERSON", "SYSTEM READY")
    assert instruction(None, 1, None, False)[0] == "One person detected."
    assert instruction(None, 2, None, False)[0] == "Two persons detected."
    assert instruction(None, 5, None, False)[0] == "5 persons detected."


def test_capture_prompts():
    s = session()
    p = s["persons"][0]
    p.update(card_path="", face_path="")
    assert instruction(s, 1, None, False)[1] == "CAPTURE"
    assert instruction(s, 1, "P1", False)[0] == "Please show your ID card and face."
    p["card_path"] = "card.jpg"
    assert instruction(s, 1, "P1", False)[0] == "ID card captured successfully. Please face the camera."
    p.update(face_path="face.jpg", card_path="")
    assert instruction(s, 1, "P1", False)[0] == "Face captured successfully. Please show your ID card."
    s["persons"].append({"id": "P2"})
    assert instruction(s, 2, "P2", False)[0].startswith("Person 2, please")
    assert instruction(s, 2, "P2", True)[0] == "Please present one ID card at a time."


def test_entry_exit_and_closure():
    s = session(2)
    assert instruction(s, 2, None, False)[0] == "Waiting for vault entry."
    s["entries"] = 1
    assert instruction(s, 0, None, False)[0] == "Waiting for remaining person."
    s["entries"] = 2
    assert instruction(s, 0, None, False)[0] == "Two persons entered the vault."
    s["exits"] = 1
    assert instruction(s, 0, None, False)[0] == "One person remaining inside."
    s["exits"] = 2
    assert instruction(s, 0, None, False)[0] == "All persons exited. Verifying vault occupancy."
    s["status"] = "COMPLETED"
    assert instruction(s, 0, None, False)[0] == "Session completed."
    assert result(s) == "COMPLIANT"


def test_mismatch_and_capture_missed():
    s = session(2, entries=3, violation=True)
    assert instruction(s, 0, None, False)[0] == "Additional person detected."
    s["entries"] = 1
    assert instruction(s, 0, None, False)[1] == "COUNT MISMATCH"
    s["entries"] = 2
    s["persons"][1]["card_path"] = ""
    assert instruction(s, 0, None, False)[0] == "ID card capture missed."
    s["persons"][1].update(card_path="late.jpg", face_path="")
    assert instruction(s, 0, None, False)[0] == "Face capture missed."
    s["persons"][1]["face_path"] = "late.jpg"
    s.update(exits=2, status="COMPLETED")
    assert result(s) == "NON-COMPLIANT"


@pytest.mark.parametrize("changes, expected", [
    ({}, "IN PROGRESS"),
    ({"review": True}, "REVIEW REQUIRED"),
    ({"exception": True, "violation": True}, "REVIEW REQUIRED"),
    ({"review": True, "violation": True}, "NON-COMPLIANT"),
    ({"status": "NO ENTRY"}, "NOT APPLICABLE"),
    ({"status": "NO ENTRY", "review": True}, "REVIEW REQUIRED"),
    ({"status": "COMPLETED", "entries": 2, "exits": 2}, "NON-COMPLIANT"),
    ({"status": "COMPLETED", "entries": 1, "exits": 0}, "REVIEW REQUIRED"),
    ({"status": "COMPLETED", "entries": 1, "exits": 1, "persons": [{"id": "P1"}]}, "NON-COMPLIANT"),
])
def test_sop_outcomes(changes, expected):
    assert result(session(**changes)) == expected
