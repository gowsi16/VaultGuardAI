"""Optional integration smoke test with installed YOLO weights and package fixture."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path

import cv2
import numpy as np
import pytest

from config import default_config
from inference.inference_worker import InferenceWorker, Observation


def test_local_yolo_observations():
    cfg = default_config()
    root = Path(__file__).parents[1]
    sample = Path(find_spec("ultralytics").origin).parent / "assets" / "bus.jpg"
    if not (root / cfg["models"]["person"]["path"]).exists() or not sample.is_file():
        pytest.skip("Requires local YOLO11n and installed Ultralytics sample image")
    worker = InferenceWorker(root, cfg, None)
    worker.load()
    assert "person" in worker.models
    image = cv2.imread(str(sample))
    frames = {key: (1, datetime.now().astimezone(), image) for key in cfg["cameras"]}
    with ThreadPoolExecutor(1) as pool:
        results = worker.observe(frames, pool)
    for name in cfg["cameras"]:
        assert results[name].valid
        assert results[name].tracks
        assert results[name].frame is image
    worker.stop()


def test_auxiliary_models_only_run_for_presenting_people(tmp_path, monkeypatch):
    from datetime import timedelta
    cfg = default_config()
    worker = InferenceWorker(tmp_path, cfg, None)
    calls = []
    monkeypatch.setattr(worker, "detect", lambda name, image: calls.append(name))
    image = np.zeros((100, 100, 3), dtype="uint8")
    start = datetime.now().astimezone()
    tracks = {11: (2, 10, 16, 90), 19: (30, 10, 65, 90)}
    worker.presentation(Observation(start, image, tracks))
    assert not calls
    worker.presentation(Observation(start + timedelta(seconds=1), image, tracks))
    assert calls == ["id_card", "face"]
    calls.clear()
    worker.captured = {"P2": {"card", "face"}}
    worker.presentation(Observation(start + timedelta(seconds=1.5), image, tracks))
    assert not calls
