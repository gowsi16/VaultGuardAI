"""SOP validation is based on aggregate counts, never on a cross-camera match."""
from core.event_manager import record
from core.occupancy_manager import seconds


def alert(s, at, name, remarks="", *, violation=False, once=None):
    if once is not None:
        if once in s["seen_alerts"]:
            return
        s["seen_alerts"].append(once)
    s["violation" if violation else "review"] = True
    event = record(s, at, name, "ALERT" if violation else "REVIEW REQUIRED", remarks=remarks)
    s["alerts"].append(event)


def check_entry(s, at):
    people, n = s["persons"], s["entries"]
    if not people:
        return
    if n > len(people):
        alert(s, at, "ADDITIONAL PERSON DETECTED",
              f"{n} entries, {len(people)} entrance candidates", violation=True)
    elif n == len(people) and n != s["matched"]:
        s["matched"] = n
        record(s, at, "Person count matched", remarks=f"{n} confirmed entries")
    required = min(n, len(people))
    missing = False
    for kind, title in (("card", "ID CARD"), ("face", "FACE")):
        if sum(bool(p[kind + "_path"]) for p in people) < required:
            missing = True
            alert(s, at, title + " CAPTURE MISSED", f"At entry {n}", violation=True, once=kind)
    if not missing and sum(p["status"] == "DONE" for p in people) < required:
        alert(s, at, "Incomplete capture records", violation=True, once="incomplete")


def reconcile(s, at, timeout, final=False):
    if 0 < s["entries"] < len(s["persons"]):
        if not s["waiting_since"]:
            s["waiting_since"] = at.isoformat()
            record(s, at, "Waiting for remaining person", "IN PROGRESS")
        if final or seconds(s["waiting_since"], at) >= timeout:
            alert(s, at, "Entrance and vault counts differ",
                  f"{len(s['persons'])} candidates, {s['entries']} entries",
                  violation=True, once="remaining")
    else:
        s["waiting_since"] = None
