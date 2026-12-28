"""Operator instructions and SOP outcome are independent of session closure."""
from core.occupancy_manager import inside


def _count(number):
    if number == 1:
        return "One person"
    if number == 2:
        return "Two persons"
    return f"{number} persons"


def _captured(person):
    return bool(person.get("card_path") and person.get("face_path"))


def _prompt(person, multiple):
    prefix = f"Person {person['id'].removeprefix('P')}, " if multiple else ""
    if person.get("card_path"):
        message = "ID card captured successfully. Please face the camera."
    elif person.get("face_path"):
        message = "Face captured successfully. Please show your ID card."
    else:
        message = "Please show your ID card and face."
    if prefix:
        # Keep the acronym capitalized after the person's number.
        if not message.startswith("ID "):
            message = message[0].lower() + message[1:]
        message = prefix + message
    return message


def instruction(s, visible: int, active: str | None, ambiguous: bool) -> tuple[str, str]:
    if not s:
        if visible:
            return f"{_count(visible)} detected.", "CONFIRMING ARRIVAL"
        return "WAITING FOR PERSON", "SYSTEM READY"
    if s["status"] == "COMPLETED":
        return "Session completed.", "COMPLETED"
    if s["status"] == "NO ENTRY":
        return "Session closed without a vault entry.", "NO ENTRY"
    if s["status"] == "INTERRUPTED":
        return "Recording ended before session closure.", "REVIEW REQUIRED"

    people = s["persons"]
    entries = s["entries"]
    remaining = inside(s)
    if entries and not remaining:
        return "All persons exited. Verifying vault occupancy.", "EXIT CONFIRMATION"
    if ambiguous:
        return "Please present one ID card at a time.", "CAPTURE"
    pending = [p for p in people if not _captured(p)]
    presenter = next((p for p in pending if p["id"] == active), None)
    if presenter:
        return _prompt(presenter, len(people) > 1), "CAPTURE"

    if s.get("exception"):
        return "Vault activity without a confirmed arrival. Review the event.", "REVIEW REQUIRED"
    if entries > len(people):
        return "Additional person detected.", "COUNT MISMATCH"
    if not entries:
        if pending:
            number = pending[0]["id"].removeprefix("P")
            return f"Person {number}, please move into the presentation zone.", "CAPTURE"
        return "Waiting for vault entry.", "AWAITING ENTRY"
    if entries < len(people):
        if s.get("violation"):
            return "Vault entry count differs from the entrance count.", "COUNT MISMATCH"
        return "Waiting for remaining person.", "AWAITING ENTRY"
    if pending:
        if any(not p.get("card_path") for p in pending):
            return "ID card capture missed.", "NON-COMPLIANT"
        return "Face capture missed.", "NON-COMPLIANT"
    if s["exits"]:
        return f"{_count(remaining)} remaining inside.", "VAULT MONITORING"
    return f"{_count(entries)} entered the vault.", "VAULT MONITORING"


def result(s) -> str:
    """A later capture cannot clear a recorded SOP violation."""
    if s.get("exception"):
        return "REVIEW REQUIRED"
    if s.get("violation"):
        return "NON-COMPLIANT"
    if s.get("review"):
        return "REVIEW REQUIRED"
    if s["status"] == "NO ENTRY":
        return "NOT APPLICABLE"
    if s["status"] == "ACTIVE":
        return "IN PROGRESS"
    if s["status"] != "COMPLETED" or not s["entries"] or inside(s) != 0:
        return "REVIEW REQUIRED"
    if len(s["persons"]) != s["entries"] or not all(map(_captured, s["persons"])):
        return "NON-COMPLIANT"
    return "COMPLIANT"
