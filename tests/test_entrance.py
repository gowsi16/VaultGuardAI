from datetime import datetime, timedelta, timezone

import pytest

from config import default_config
from engines.entrance_engine import EntranceEngine, center, contains


AT = datetime(2026, 12, 24, tzinfo=timezone.utc)
SHAPE = (500, 1000, 3)
LEFT = (200, 100, 400, 400)
RIGHT = (660, 100, 860, 400)


@pytest.fixture
def engine():
    return EntranceEngine(default_config())


def seen(engine, time, tracks):
    return engine.observe(AT + timedelta(seconds=time), tracks, SHAPE)


def test_entrance_confirmation_and_dynamic_people(engine):
    tracks = {3: LEFT, 4: RIGHT, 7: (425, 100, 635, 400)}
    assert seen(engine, 0, tracks) == {}
    assert engine.visible == tracks
    assert seen(engine, 0.99, tracks) == {}
    assert seen(engine, 1.0, tracks) == {"P1": LEFT, "P2": RIGHT, "P3": tracks[7]}


def test_normalized_center_boundary_and_ignored(engine):
    assert center(LEFT, SHAPE) == (0.3, 0.5)
    ignored = [[0.2, 0.2], [0.3, 0.2], [0.3, 0.8], [0.2, 0.8]]
    assert contains(ignored, (0.3, 0.5))
    engine.roi["ignored"] = [ignored]
    seen(engine, 0, {1: LEFT, 2: RIGHT, 3: (0, 100, 30, 400), 4: (100, 0, 100, 200)})
    assert engine.visible == {2: RIGHT}


def test_track_id_change_and_duplicate_suppression(engine):
    seen(engine, 0, {10: LEFT})
    assert seen(engine, 1, {50: LEFT}) == {"P1": LEFT}
    assert seen(engine, 1.1, {50: LEFT, 1: (201, 100, 401, 400)}) == {"P1": LEFT}
    assert engine.visible == {50: LEFT}
    assert seen(engine, 1.2, {}) == {}
    moved = (260, 100, 460, 400)
    assert seen(engine, 2.5, {6: moved, 9: RIGHT}) == {"P1": moved}
    assert seen(engine, 3.5, {6: moved, 9: RIGHT}) == {"P1": moved, "P2": RIGHT}


def test_confirmation_excludes_missing_intervals(engine):
    seen(engine, 0, {1: LEFT})
    seen(engine, .6, {1: LEFT})
    seen(engine, .7, {})
    assert not seen(engine, .8, {1: LEFT})
    assert not seen(engine, 1.0, {1: LEFT})
    assert seen(engine, 1.2, {1: LEFT}) == {"P1": LEFT}


def test_extended_miss_breaks_confirmation(engine):
    seen(engine, 0, {1: LEFT})
    seen(engine, .9, {1: LEFT})
    seen(engine, 1, {})
    assert not seen(engine, 2, {1: LEFT})
    assert not seen(engine, 2.9, {1: LEFT})
    assert seen(engine, 3, {1: LEFT}) == {"P1": LEFT}


def test_new_and_recovered_sessions(engine):
    seen(engine, 0, {1: LEFT})
    seen(engine, 1, {1: LEFT})
    assert not seen(engine, 4, {1: RIGHT})
    assert seen(engine, 5, {1: RIGHT}) == {"P2": RIGHT}
    engine.reset(count=5)
    assert not engine.visible
    seen(engine, 6, {1: RIGHT})
    assert seen(engine, 7, {1: RIGHT}) == {"P6": RIGHT}
    engine.reset()
    seen(engine, 8, {1: RIGHT})
    assert seen(engine, 9, {1: RIGHT}) == {"P1": RIGHT}


def test_nearby_people_do_not_share_track(engine):
    seen(engine, 0, {2: LEFT})
    seen(engine, 1, {2: LEFT})
    near = (275, 100, 475, 400)
    assert seen(engine, 1.2, {1: near, 2: LEFT}) == {"P1": LEFT}
    assert seen(engine, 2.2, {1: near, 2: LEFT}) == {"P1": LEFT, "P2": near}
