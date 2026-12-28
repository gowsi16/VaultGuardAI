"""A synthetic motion fixture runs through real decoders, models and the desktop runtime.

Deliberately use different bundled examples on each camera. No identity link is possible.
This exercises plumbing and temporal decisions, not field detection accuracy.
"""
from importlib.util import find_spec
from pathlib import Path
from time import monotonic, sleep

import cv2
import numpy as np
import pytest

from config import default_config
from core.runtime import Runtime
from database.database_manager import Database
from ui.main_window import MainWindow


def test_face_and_round_trip_without_card(tmp_path, qt, monkeypatch):
    cfg = default_config()
    root = Path(__file__).resolve().parents[1]
    assets = Path(find_spec("ultralytics").origin).parent / "assets"
    for name in ("person", "face"):
        path = root / cfg["models"][name]["path"]
        if not path.is_file():
            pytest.skip("Requires the local YOLO11n and YuNet files")
        cfg["models"][name]["path"] = str(path)
    if not all((assets / f).is_file() for f in ("bus.jpg", "zidane.jpg")):
        pytest.skip("Requires package sample images")
    monkeypatch.setenv("YOLO_CONFIG_DIR", str(tmp_path))
    cfg["system"].update(video_mode=True, inference_fps=8, empty_seconds=.5,
                         confirmation_seconds=.25, stable_seconds=.25)
    roi = cfg["roi"]["vault"]
    roi["line"] = [[0., .72], [1., .72]]
    roi["inside"] = [[0., .72], [1., .72], [1., 1.], [0., 1.]]
    roi["outside"] = [[0., 0.], [1., 0.], [1., .72], [0., .72]]
    visitor = cv2.imread(str(assets / "zidane.jpg"))[:, 650:].copy()
    cutout = cv2.resize(cv2.imread(str(assets / "bus.jpg"))[345:970, 25:254], (138, 375))
    trajectory = [None]*7 + [10, 10, 40, 70, 100, 135, 170, 170, 170,
                              135, 100, 70, 40, 10, 10] + [None]*7
    for name, c in cfg["cameras"].items():
        source = str(tmp_path / f"{name}.avi")
        c.update(type="file", file=source)
        size = (630, 720) if name == "entrance" else (640, 600)
        writer = cv2.VideoWriter(source, cv2.VideoWriter_fourcc(*"MJPG"), 8, size)
        assert writer.isOpened()
        try:
            for i, y in enumerate(trajectory):
                frame = np.zeros((size[1], size[0], 3), np.uint8)
                if name == "entrance" and i < 7:
                    frame = visitor
                if name == "vault" and y is not None:
                    frame[y:y+375, 230:368] = cutout
                writer.write(frame)
        finally:
            writer.release()
    db = Database(tmp_path / "storage" / "video-tests")
    window = MainWindow(tmp_path, cfg, db)
    runtime = Runtime(tmp_path, cfg, db, window)
    runtime.start()
    try:
        deadline = monotonic() + 90
        while monotonic() < deadline:
            qt.processEvents()
            assert not window.system_fault, window.system_fault
            if all(value == "Ended" for value in window.camera_states.values()):
                break
            sleep(.015)
        else:
            pytest.fail("Playback did not complete")
    finally:
        runtime.stop()
        window.close()
        window.deleteLater()
        qt.processEvents()
    row, = db.history()
    s = db.get(row["id"])
    assert row["status"] == "COMPLETED", row
    assert row["count"] == row["faces"] == row["entries"] == row["exits"] == 1
    assert row["cards"] == 0 and row["compliance"] == "NON-COMPLIANT"
    assert [e["name"] for e in s["alerts"]] == ["ID CARD CAPTURE MISSED"]
    assert s["crossings"][-1]["stay"] == s["occupied"] > 0
    assert (db.directory / row["report"]).is_file()
    assert (db.directory / s["persons"][0]["face_path"]).is_file()
    for event in s["crossings"]:
        assert cv2.imread(str(db.directory / event["evidence"])).shape == (600, 640, 3)
