from core.workflow_steps import project


def by_key(steps):
    return {step['key']: step for step in steps}


def test_startup_pending_and_unavailable():
    steps = by_key(project('P1', [], face_available=False))
    assert steps['person_detected']['status'] == 'Pending'
    assert steps['face']['status'] == 'Unavailable'
    assert all(step['time'] is None for step in steps.values())


def test_independent_capture_and_real_timestamp():
    events = [{'journey_id': 'P1', 'event': 'person_detected', 'time': '2026-01-01T10:00:00'},
              {'journey_id': 'P2', 'event': 'card_captured', 'time': '2026-01-01T10:01:00'}]
    evidence = [{'journey_id': 'P1', 'kind': 'face', 'path': 'sessions/face.jpg',
                 'time': '2026-01-01T10:02:00'}]
    p1 = by_key(project('P1', events, evidence=evidence))
    p2 = by_key(project('P2', events, evidence=evidence))
    assert p1['face']['status'] == 'Done'
    assert p1['face']['time'] == '2026-01-01T10:02:00'
    assert p1['card']['status'] == 'Pending'
    assert p2['face']['status'] == 'Pending'
    assert p2['card']['status'] == 'Pending'


def test_entry_exit_independent_of_missing_rfid():
    events = [{'journey_id': 'P1', 'event': 'person_entered', 'time': '2026-01-01T10:03:00'},
              {'journey_id': 'P1', 'event': 'person_exited', 'time': '2026-01-01T10:08:00'}]
    steps = by_key(project('P1', events))
    assert steps['rfid']['status'] == 'Pending'
    assert steps['entry']['status'] == steps['inside']['status'] == steps['exit']['status'] == 'Done'
