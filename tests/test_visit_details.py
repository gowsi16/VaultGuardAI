from datetime import datetime, timedelta, timezone

from core.visit_details import visit_details


def test_completed_open_and_missing_entry_visits():
    start = datetime(2026, 12, 29, 10, tzinfo=timezone.utc)
    end = start + timedelta(hours=1, minutes=2, seconds=3)
    rows = visit_details(
        [dict(id='V1', journey_id='P1', entry=start.isoformat(), exit=end.isoformat()),
         dict(id='V2', journey_id='P2', entry=start.isoformat(), exit=None)],
        [dict(visit_id='V1', kind='entry', path='entry.jpg'),
         dict(visit_id='V1', kind='exit', path='exit.jpg')],
        [dict(event='unresolved_exit', journey_id='P3', time=end.isoformat())], end)
    assert rows[0]['dwell'] == '01:02:03'
    assert (rows[0]['entry_path'], rows[0]['exit_path']) == ('entry.jpg', 'exit.jpg')
    assert rows[1]['state'] == 'Exit Pending' and rows[1]['dwell'] == '01:02:03'
    assert rows[2]['entry'] is None and rows[2]['exit'] == end.isoformat()
    assert rows[2]['dwell'] == 'Incomplete'
