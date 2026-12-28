from datetime import datetime, timedelta, timezone

import pytest

from config import default_config
from engines.crossing_engine import CrossingEngine, in_vault

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
SHAPE = (1080, 1920, 3)


def box(y, x=0.5, shape=SHAPE):
    h, w = shape[:2]
    return (x - 0.05) * w, (y - 0.2) * h, (x + 0.05) * w, y * h


def run(engine, series, x=0.5, start=0):
    events = []
    for i, y in enumerate(series, start):
        at = START + timedelta(seconds=i * 0.1)
        events += engine.observe(at, {} if y is None else {8: box(y, x)}, SHAPE)
    return events


@pytest.mark.parametrize(("series", "directions"), [
    ([0.30, 0.48, 0.50, 0.51, 0.57, 0.58, 0.60, 0.70], ["ENTRY"]),
    ([0.72, 0.60, 0.40, 0.30], ["EXIT"]),
    ([0.35, 0.61, 0.39, 0.37], []),
    ([0.40, 0.51, 0.49, 0.50, 0.51] * 3, []),
    ([0.475, 0.525, 0.525, 0.526], []),
    ([0.3, 0.65, 0.70, 0.40, 0.38, 0.65, 0.70], ["ENTRY", "EXIT", "ENTRY"]),
    ([0.3, None, None, 0.65, 0.7], ["ENTRY"]),
    ([0.3, 0.67, None, 0.7], []),
    ([0.3] + [None] * 25 + [0.65, 0.7], []),
])
def test_crossings(series, directions):
    assert run(CrossingEngine(default_config()), series) == [(8, d) for d in directions]


@pytest.mark.parametrize("line", [0.4, 0.6])
def test_zone_boundary_and_line_can_be_separate(line):
    cfg = default_config()
    cfg["roi"]["vault"]["line"] = [[0, line], [1, line]]
    series = [0.3, 0.42, 0.45, 0.54, 0.55, 0.64, 0.67]
    assert run(CrossingEngine(cfg), series) == [(8, "ENTRY")]


def test_finite_segment_and_ignored_areas():
    cfg = default_config()
    roi = cfg["roi"]["vault"]
    roi["line"] = [[0.3, 0.5], [0.7, 0.5]]
    roi["ignored"] = [[[0.4, 0.4], [0.6, 0.4], [0.6, 0.7], [0.4, 0.7]]]
    series = [0.3, 0.75, 0.8]
    assert not run(CrossingEngine(cfg), series, x=0.2)
    assert not run(CrossingEngine(cfg), series, x=0.5)
    assert run(CrossingEngine(cfg), series, x=0.65) == [(8, "ENTRY")]
    assert not in_vault(roi, box(0.64), SHAPE)
    assert in_vault(roi, box(0.64, 0.7), SHAPE)


def test_vertical_reversed_crossing_and_resolution_change():
    cfg = default_config()
    roi = cfg["roi"]["vault"]
    roi.update(line=[[0.5, 0], [0.5, 1]], reverse=True,
               outside=[[0, 0], [0.5, 0], [0.5, 1], [0, 1]],
               inside=[[0.5, 0], [1, 0], [1, 1], [0.5, 1]])
    engine = CrossingEngine(cfg)
    assert in_vault(roi, box(0.8, 0.35), SHAPE)
    assert not in_vault(roi, box(0.8, 0.75), SHAPE)
    assert not engine.observe(START, {7: box(0.8, 0.35)}, SHAPE)
    shape = (720, 1280)
    right = {7: box(0.8, 0.85, shape)}
    assert not engine.observe(START + timedelta(seconds=0.1), right, shape)
    assert engine.observe(START + timedelta(seconds=0.2), right, shape) == [(7, "EXIT")]


def test_simultaneous_tracks_and_duplicate_boxes():
    engine = CrossingEngine(default_config())
    results = []
    for i, y in enumerate([0.33, 0.56, 0.58]):
        tracks = {1: box(y, 0.25), 2: box(1 - y, 0.7), 3: box(y, 0.251)}
        results += engine.observe(START + timedelta(seconds=i), tracks, SHAPE)
    assert results == [(1, "ENTRY"), (2, "EXIT")]


def test_reset_and_replayed_observations():
    engine = CrossingEngine(default_config())
    assert not run(engine, [0.35, 0.65])
    assert not run(engine, [0.65, 0.67])
    assert run(engine, [0.67], start=2) == [(8, "ENTRY")]
    engine.reset()
    assert not run(engine, [0.4, 0.3, 0.3])
