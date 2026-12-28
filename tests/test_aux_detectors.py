from importlib.util import find_spec
from pathlib import Path

import cv2
import numpy as np
import pytest

from config import default_config
from inference.door_detector import DoorDetector
from inference.face_detector import FaceDetector
from inference.id_card_detector import IDCardDetector
from inference.person_detector import canonical_name


ROOT = Path(__file__).resolve().parents[1]


def test_missing_weights_never_return_evidence(tmp_path):
    frame = np.zeros((128, 128, 3), dtype=np.uint8)
    cfg = default_config()
    for detector in (IDCardDetector, FaceDetector):
        missing = detector(tmp_path, cfg)
        assert missing.status == "Missing"
        assert missing.detect(frame) == []
    door = DoorDetector(tmp_path, cfg)
    assert door.status == "Disabled" and door.detect(frame) is None


def test_yunet_on_sample_image():
    cfg = default_config()
    path = Path(find_spec("ultralytics").origin).parent / "assets" / "zidane.jpg"
    if not path.is_file() or not (ROOT / cfg["models"]["face"]["path"]).is_file():
        pytest.skip("Install the YuNet model and the packaged Ultralytics fixture")
    image = cv2.imread(str(path))
    detector = FaceDetector(ROOT, cfg)
    assert detector.status == "Loaded"
    boxes = detector.detect(image)
    assert boxes
    # At least one face is in the right half of the full-size, landscape sample.
    assert any(x1 > image.shape[1] / 2 for x1, *_ in boxes)
    for x1, y1, x2, y2, score in boxes:
        assert 0 <= x1 < x2 <= image.shape[1] and 0 <= y1 < y2 <= image.shape[0]
        assert score >= cfg["models"]["face"]["confidence"]
    assert not detector.detect(np.zeros((200, 400, 3), dtype=np.uint8))


def test_id_card_rejects_generic_yolo(tmp_path, monkeypatch):
    cfg = default_config()
    model = ROOT / cfg["models"]["person"]["path"]
    if not model.is_file():
        pytest.skip("Install local YOLO11n weights")
    monkeypatch.setenv("YOLO_CONFIG_DIR", str(tmp_path))
    cfg["models"]["id_card"]["path"] = str(model)
    detector = IDCardDetector(ROOT, cfg)
    assert detector.status == "Invalid"
    assert "id_card" == detector.labels[canonical_name("ID Card")]
    assert "card" not in detector.labels


def test_door_state_requires_both_labels_and_unambiguous_roi(tmp_path, monkeypatch):
    cfg = default_config()
    (tmp_path / "door.pt").write_bytes(b"test")
    cfg["models"]["door"].update(enabled=True, path="door.pt")
    cfg["roi"]["vault"].update(
        door=[[.25, .25], [.75, .25], [.75, .75], [.25, .75]],
        ignored=[[[.25, .25], [.36, .25], [.36, .36], [.25, .36]]],
    )
    labels = {0: "open"}

    def load(self, path):
        self.model, self.status, self.classes = object(), "Loaded", labels

    monkeypatch.setattr(DoorDetector, "_load", load)
    assert DoorDetector(tmp_path, cfg).status == "Invalid"
    labels[1] = "closed"
    detector = DoorDetector(tmp_path, cfg)
    assert detector.status == "Loaded"
    observations = [(0, 0, 12, 12, .95, "closed")]

    def labeled(crop):
        assert crop.shape[:2] == (100, 100)
        return observations

    monkeypatch.setattr(detector, "labeled", labeled)
    frame = np.zeros((200, 200, 3), dtype=np.uint8)
    assert detector.detect(frame) is None
    observations.append((20, 20, 80, 80, .95, "open"))
    assert detector.detect(frame) == "open"
    observations.append((40, 40, 90, 90, .85, "closed"))
    assert detector.detect(frame) is None
