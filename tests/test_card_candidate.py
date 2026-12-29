import cv2
import numpy as np

from inference.card_candidate import CardCandidateDetector
from core.workflow_steps import project


def scene(polygon=None, *, blur=False, glare=False, cover=False):
    image = np.full((480, 400, 3), 85, np.uint8)
    if polygon is not None:
        polygon = np.asarray(polygon, np.int32)
        cv2.fillConvexPoly(image, polygon, (212, 212, 212))
        cv2.polylines(image, [polygon], True, (12, 12, 12), 3)
        x, y = polygon.min(axis=0)
        for offset in (17, 31, 45):
            cv2.line(image, (int(x + 20), int(y + offset)), (int(x + 80), int(y + offset)), (25, 25, 25), 2)
        if cover:
            cv2.rectangle(image, (int(x + 70), int(y - 4)), (int(x + 150), int(y + 90)), (85, 85, 85), -1)
        if glare:
            cv2.rectangle(image, (int(x + 25), int(y + 8)), (int(x + 145), int(y + 70)), (255, 255, 255), -1)
    if blur:
        image = cv2.GaussianBlur(image, (31, 31), 12)
    return image


def detector(**settings):
    return CardCandidateDetector({'minimum_size': 40, 'aspect_tolerance': .6,
                                  'sharpness_threshold': 35, **settings})


def test_clear_tilted_and_portrait_candidates():
    for polygon in ([[80, 200], [270, 190], [280, 305], [90, 315]],
                    [[140, 135], [260, 145], [250, 325], [130, 315]]):
        found = detector().detect(scene(polygon), (25, 40, 360, 460))
        assert len(found) == 1
        assert found[0]['image'].size
        assert found[0]['status'] == 'Card Candidate Detected'


def test_empty_blurry_glare_and_partly_hidden():
    polygon = [[80, 200], [270, 200], [270, 315], [80, 315]]
    assert not detector().detect(scene(), (25, 40, 360, 460))
    for image in (scene(polygon, blur=True), scene(polygon, glare=True), scene(polygon, cover=True)):
        assert all(item['status'] != 'Reference Matched' for item in detector().detect(image, (25, 40, 360, 460)))


def test_phone_and_paper_remain_unverified_candidates():
    for polygon in ([[120, 140], [240, 140], [240, 330], [120, 330]],
                    [[80, 200], [280, 200], [280, 320], [80, 320]]):
        assert all(item['reference'] is None for item in detector().detect(scene(polygon), (25, 40, 360, 460)))


def test_missing_references_and_person_isolation(tmp_path):
    candidate = detector(mode='reference')
    image = scene([[80, 200], [270, 200], [270, 315], [80, 315]])
    assert candidate.detect(image, (25, 40, 360, 460))[0]['reference'] is None
    assert not candidate.detect(image, (280, 40, 390, 460))
    assert CardCandidateDetector({'mode': 'reference'}, [tmp_path / 'missing.png']).references == []


def test_contour_evidence_requires_review():
    steps = {step['key']: step for step in project('J1', [], evidence=[
        dict(journey_id='J1', kind='card_candidate', path='sessions/J1/candidate.jpg', time='2026-01-01T10:00:00')])}
    assert steps['card']['status'] == 'Incomplete'
    assert steps['card']['time'] is None


def test_orb_reference_requires_geometric_match(tmp_path):
    reference = np.random.default_rng(5).integers(0, 255, (120, 190, 3), dtype=np.uint8)
    path = tmp_path / 'reference.png'
    assert cv2.imwrite(str(path), reference)
    matcher = CardCandidateDetector({'mode': 'reference'}, [path])
    assert matcher._match(reference) == path.name
    assert matcher._match(np.zeros_like(reference)) is None
