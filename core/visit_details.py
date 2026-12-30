"""Presentation of persisted vault visits and their linked evidence."""
from datetime import datetime


def hms(seconds):
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f'{hours:02}:{minutes:02}:{seconds:02}'


def visit_details(visits, evidence=(), events=(), at=None):
    at = at or datetime.now().astimezone()
    snapshots = {}
    for record in evidence:
        if record.get('visit_id') and record.get('kind') in ('entry', 'exit') and record.get('available', 1):
            snapshots[(record['visit_id'], record['kind'])] = record.get('path')
    result = []
    for visit in visits:
        entry, exit_time = visit.get('entry'), visit.get('exit')
        if entry and exit_time:
            seconds = max(0, (datetime.fromisoformat(exit_time) - datetime.fromisoformat(entry)).total_seconds())
            dwell = hms(seconds)
            state = 'Completed'
        elif entry:
            dwell = hms((at - datetime.fromisoformat(entry)).total_seconds())
            state = 'Exit Pending'
        else:
            dwell = 'Incomplete'
            state = 'Incomplete'
        result.append(dict(visit_id=visit.get('id'), person_id=visit.get('journey_id'),
                           entry=entry, exit=exit_time, dwell=dwell, total_dwell_time=dwell, state=state,
                           zone_id=visit.get('zone_id'), camera_id=visit.get('camera_id'),
                           credential=visit.get('credential'), status=visit.get('status'),
                           compliance=visit.get('compliance'),
                           entry_path=snapshots.get((visit.get('id'), 'entry')),
                           exit_path=snapshots.get((visit.get('id'), 'exit'))))
    # An unmatched physical exit has an exit timestamp but no visit to attach it to.
    for event in events:
        if event.get('event') == 'unresolved_exit':
            result.append(dict(visit_id=None, person_id=event.get('journey_id'),
                               entry=None, exit=event.get('time'), dwell='Incomplete', total_dwell_time='Incomplete',
                               state='Incomplete', entry_path=None, exit_path=None))
    return result
