from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from config import default_config
from engines.capture_engine import CaptureEngine
from engines.quality_engine import crop


AT = datetime(2026, 12, 24, tzinfo=timezone.utc)
FRAME = np.random.default_rng(10).integers(0, 256, (500, 800, 3), dtype=np.uint8)
PERSON = (140, 40, 420, 490)
OTHER = (445, 40, 710, 490)
FACE = (230, 55, 320, 165, .96)
CARD = (225, 255, 345, 325, .91)
CARD2 = (490, 255, 610, 325, .93)
FACE2 = (505, 50, 595, 160, .95)


@pytest.fixture
def engine():
    return CaptureEngine(default_config())


@pytest.fixture
def people():
    return [{"id": "P1", "card_path": "", "face_path": ""}]


def observe(engine, people, t, cards=(), faces=(), visible=None, confirmed=None, frame=FRAME):
    if confirmed is None:
        confirmed = {"P1": PERSON}
    if visible is None:
        visible = dict(enumerate(confirmed.values()))
    return engine.observe(AT + timedelta(seconds=t), frame, confirmed, visible, people, cards, faces)


def stable(engine, people, start=0, **kwargs):
    for delta in (0, .2, .4):
        result = observe(engine, people, start + delta, **kwargs)
    return result


@pytest.mark.parametrize("first, second", [("face", "card"), ("card", "face")])
def test_independent_evidence_and_no_duplicates(engine, people, first, second):
    initial = {"cards": [CARD]} if first == "card" else {"faces": [FACE]}
    assert observe(engine, people, 0) == ("P1", {}, False)
    label, images, ambiguous = stable(engine, people, start=1, **initial)
    assert label == "P1" and not ambiguous and set(images) == {first}
    people[0][first + "_path"] = "saved.jpg"
    assert stable(engine, people, start=2, **initial) == ("P1", {}, False)
    _, images, _ = stable(engine, people, start=3, cards=[CARD], faces=[FACE])
    assert set(images) == {second}
    people[0][second + "_path"] = "saved.jpg"
    assert stable(engine, people, start=4, cards=[CARD], faces=[FACE]) == (None, {}, False)


def test_multi_person_queue_and_correct_crops(engine, people):
    people.append({"id": "P2"})
    options = dict(confirmed={"P1": PERSON, "P2": OTHER}, faces=[FACE2, FACE], cards=[CARD, CARD2])
    active, images, amb = stable(engine, people, **options)
    assert active == "P1" and not amb
    assert np.array_equal(images["face"], crop(FRAME, FACE))
    assert np.array_equal(images["card"], crop(FRAME, CARD))
    people[0].update(card_path="saved", face_path="saved")
    active, images, amb = stable(engine, people, start=1, **options)
    assert active == "P2" and not amb
    assert np.array_equal(images["face"], crop(FRAME, FACE2))
    assert np.array_equal(images["card"], crop(FRAME, CARD2))


def test_ambiguity_includes_unconfirmed_and_completed_people(engine, people):
    overlapping = (200, 50, 505, 475)
    options = dict(cards=[CARD], faces=[FACE], visible={1: PERSON, 9: overlapping})
    assert stable(engine, people, **options) == ("P1", {}, True)
    people.append({"id": "P2", "card_path": "saved", "face_path": "saved"})
    assert stable(engine, people, start=1, confirmed={"P1": PERSON, "P2": overlapping},
                  **options) == ("P1", {}, True)
    assert stable(engine, people, start=2, cards=[CARD, (220, 350, 330, 410, .8)]) == ("P1", {}, True)


def test_exclude_card_portrait_and_face_outside_head(engine, people):
    portrait_card = (190, 48, 370, 170, .99)
    _, images, _ = stable(engine, people, cards=[portrait_card],
                          faces=[FACE, (225, 300, 305, 390, .93)])
    assert set(images) == {"card"}


def test_ignore_wrong_zone_and_discard_unfinished_candidate(engine, people):
    observe(engine, people, 0, cards=[CARD])
    observe(engine, people, .2, cards=[CARD])
    assert observe(engine, people, .3, cards=[CARD], confirmed={"P1": (0, 60, 149, 420)}) == (None, {}, False)
    assert observe(engine, people, .4, cards=[CARD]) == ("P1", {}, False)
    assert stable(engine, people, start=1, cards=[(118, 200, 230, 280, .8)]) == ("P1", {}, False)


def test_time_gaps_stability_and_best_frame(engine, people):
    observe(engine, people, 0, faces=[FACE])
    observe(engine, people, .2, faces=[FACE])
    assert not observe(engine, people, 4, faces=[FACE])[1]
    assert not observe(engine, people, 4.1, faces=[FACE])[1]
    assert not observe(engine, people, 4.2, faces=[FACE])[1]
    assert not observe(engine, people, 4.3, faces=[(320, 55, 410, 165, .98)])[1]
    engine.reset()
    other = 255 - FRAME
    observe(engine, people, 5, cards=[CARD])
    observe(engine, people, 5.2, cards=[(*CARD[:4], .99)], frame=other)
    _, images, _ = observe(engine, people, 5.4, cards=[CARD])
    assert np.array_equal(images["card"], crop(other, CARD))


def test_blurred_obstructed_small_and_low_confidence(engine, people):
    flat = np.full_like(FRAME, 100)
    for frame in [flat, flat.copy()]:
        assert not stable(engine, people, frame=frame, cards=[CARD], faces=[FACE])[1]
    flat[255:270, 225:250] = FRAME[255:270, 225:250]
    assert not stable(engine, people, start=1, frame=flat, cards=[CARD])[1]
    assert not stable(engine, people, start=2, cards=[(*CARD[:4], .2)],
                      faces=[(240, 90, 265, 125, .99)])[1]


def test_edge_padding_is_clamped_and_image_independent():
    image = crop(FRAME, (0, 0, 100, 100))
    assert image.shape == (108, 108, 3)
    assert not np.shares_memory(image, FRAME)
