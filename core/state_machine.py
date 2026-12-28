"""Session records are JSON-compatible so a committed transition can be recovered."""
from core.occupancy_manager import seconds


def begin(sid, now, settings, exception):
    return dict(id=sid, start=now.isoformat(), end=None, branch=settings["branch"],
                device_id=settings["device_id"], status="ACTIVE", compliance="IN PROGRESS",
                exception=exception, review=exception, violation=False, persons=[], entries=0, exits=0,
                events=[], alerts=[], crossings=[], stays={}, occupied=0.0, occupied_since=None,
                last_activity=now.isoformat(), waiting_since=None, matched=0, seen_alerts=[])


def new_person(label, now):
    return dict(id=label, arrived=now.isoformat(), person_path="", card_path="", face_path="",
                card_time=None, face_time=None, status="PENDING")


def closure(s, now, empty, settings):
    if s["entries"]:
        if empty and s["entries"] == s["exits"]:
            return "COMPLETED"
    elif empty and seconds(s["last_activity"], now) >= settings["inactivity_seconds"]:
        return "NO ENTRY"
    return None
