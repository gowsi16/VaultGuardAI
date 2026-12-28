"""Stable event IDs derived from the session sequence and append-only journal."""
def record(s, at, name, status="DONE", person="", evidence="", remarks=""):
    event = dict(id=f"{s['id']}-E{len(s['events'])+1:05d}", session_id=s["id"],
                 name=name, time=at.isoformat(), status=status, person=person,
                 evidence=evidence or "", remarks=remarks)
    s["events"].append(event)
    return event
