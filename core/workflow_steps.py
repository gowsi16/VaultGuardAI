"""Evidence-backed, per-person SOP projection for the live dashboard."""

STEPS = (
    ("person_detected", "Person detected"),
    ("approaching", "Person approaching"),
    ("face", "Face captured"),
    ("card", "ID card captured"),
    ("rfid", "RFID detected"),
    ("entry", "Vault entry confirmed"),
    ("inside", "Inside monitoring"),
    ("exit", "Vault exit confirmed"),
)

EVENTS = {
    "person_detected": "person_detected",
    "person_approaching": "approaching",
    "face_captured": "face",
    "card_captured": "card",
    "rfid_detected": "rfid",
    "person_entered": "entry",
    "entry_confirmed": "entry",
    "person_exited": "exit",
    "exit_confirmed": "exit",
}


def project(person_id, events, *, evidence=(), face_available=True, card_available=True, rfid_available=True):
    """Return steps with timestamps only from real, associated evidence events."""
    done = {}
    for event in events:
        if event.get("journey_id", event.get("person")) != person_id:
            continue
        key = EVENTS.get(event.get("event", ""))
        if key and event.get("time") and key not in done:
            done[key] = event["time"]
    for kind in ("face", "card"):
        done.pop(kind, None)
        matches = [record["time"] for record in evidence if record.get("journey_id") == person_id
                   and record.get("kind") == kind and record.get("path")]
        if matches:
            done[kind] = min(matches)
    if "entry" in done:
        done["inside"] = done["entry"]
    unavailable = {"face": not face_available, "card": not card_available,
                   "rfid": not rfid_available}
    card_candidate = any(record.get('journey_id') == person_id and
                         record.get('kind') == 'card_candidate' and record.get('path') for record in evidence)
    return [dict(key=key, name=name,
                 status="Not Active" if key == 'rfid' and rfid_available == 'inactive' else
                        "Done" if key in done else "Unavailable" if unavailable.get(key) else
                        "Incomplete" if key == 'card' and card_candidate else "Pending",
                 time=done.get(key)) for key, name in STEPS]
