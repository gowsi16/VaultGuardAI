from importlib.util import find_spec
from pathlib import Path

import cv2
import numpy as np
import pytest

from config import default_config
from inference.person_detector import PersonDetector, YoloDetector
from inference.person_tracker import PersonTracker


ROOT = Path(__file__).resolve().parents[1]


def test_detector_requires_local_compatible_files(tmp_path):
    cfg = default_config()
    model = cfg["models"]["person"]
    assert PersonDetector(tmp_path, cfg).status == "Missing"
    model["enabled"] = False
    assert PersonDetector(tmp_path, cfg).status == "Disabled"
    model.update(enabled=True, path="https://invalid.invalid/yolo11n.pt")
    assert PersonDetector(tmp_path, cfg).status == "Invalid"
    model["path"] = "invalid.pt"
    (tmp_path / model["path"]).touch()
    assert PersonDetector(tmp_path, cfg).status == "Invalid"
    model.update(path="bad_openvino_model", backend="openvino")
    (tmp_path / model["path"]).mkdir()
    assert PersonDetector(tmp_path, cfg).status == "Invalid"


def test_two_trackers_and_recovery(monkeypatch, tmp_path):
    monkeypatch.setenv("YOLO_CONFIG_DIR", str(tmp_path))
    tracker = PersonTracker(default_config())
    shape = (576, 1024, 3)
    people = [(10, 20, 100, 320, .96), (560, 15, 620, 310, .88)]
    entrance = tracker.update("entrance", people, shape)
    vault = tracker.update("vault", people[:1], shape)
    assert len(entrance) == 2 and len(vault) == 1
    assert not tracker.update("entrance", [], shape)
    assert set(tracker.update("entrance", people, shape)) == set(entrance)
    assert set(tracker.update("vault", people[:1], shape)) == set(vault)
    tracker.reset()
    assert not tracker.update("vault", [], shape)
    assert set(entrance).isdisjoint(tracker.update("entrance", people, shape))


def test_offline_yolo_person_and_class_filter(tmp_path, monkeypatch):
    cfg = default_config()
    model = ROOT / cfg["models"]["person"]["path"]
    assets = Path(find_spec("ultralytics").origin).parent / "assets"
    if not model.is_file() or not (assets / "bus.jpg").is_file():
        pytest.skip("Install YOLO11n weights and the Ultralytics sample image for integration testing")
    monkeypatch.setenv("YOLO_CONFIG_DIR", str(tmp_path))
    detector = PersonDetector(ROOT, cfg)
    assert detector.status == "Loaded"
    from ultralytics.utils import AUTOINSTALL, ONLINE
    assert not AUTOINSTALL and not ONLINE
    image = cv2.imread(str(assets / "bus.jpg"))
    boxes = detector.detect(image)
    assert boxes and set(detector.classes.values()) == {"person"}
    for x1, y1, x2, y2, score in boxes:
        assert 0 <= x1 < x2 <= image.shape[1] and 0 <= y1 < y2 <= image.shape[0]
        assert score >= cfg["models"]["person"]["confidence"]
    assert PersonTracker(cfg).update("entrance", boxes, image.shape)
    assert not detector.detect(np.zeros_like(image))

    class WrongLabels(YoloDetector):
        key = "person"
        labels = {"unrelatedclass": "unrelated"}

    rejected = WrongLabels(ROOT, cfg)
    assert rejected.status == "Invalid" and not rejected.detect(image)
