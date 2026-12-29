"""Offline, real-model test. All recordings, database records and outputs live under tmp_path."""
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


def _record(path, sample, entrance):
    height, width = sample.shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 5, (width, height))
    try:
        assert writer.isOpened()
        empty = np.zeros_like(sample)
        for index in range(16):
            writer.write(sample if entrance and index < 7 else empty)
    finally:
        writer.release()


def test_synchronized_arrival_evidence_and_automatic_report(qt, tmp_path, monkeypatch):
    cfg = default_config()
    root = Path(__file__).resolve().parents[1]
    package = find_spec("ultralytics")
    if not package:
        pytest.skip("Ultralytics unavailable")
    sample_file = Path(package.origin).parent / "assets" / "zidane.jpg"
    weights = root / cfg["models"]["person"]["path"]
    if not weights.is_file() or not sample_file.is_file():
        pytest.skip("Requires the local YOLO11n model and installed Ultralytics sample")
    monkeypatch.setenv("YOLO_CONFIG_DIR", str(tmp_path / "storage"))
    cfg["models"]["person"]["path"] = str(weights)
    cfg["models"]["face"]["path"] = str(root / cfg["models"]["face"]["path"])
    # The custom card model always resolves within the empty test directory.
    cfg["system"].update(video_mode=True, inference_fps=5, confirmation_seconds=.4, inactivity_seconds=1.)
    sample = cv2.imread(str(sample_file))
    assert sample is not None
    for name, camera in cfg["cameras"].items():
        video = tmp_path / f"{name}.avi"
        _record(video, sample, name == "entrance")
        camera.update(type="file", file=str(video))
    db = Database(tmp_path / "storage" / "video-tests")
    db.save_settings(cfg)
    window = MainWindow(tmp_path, cfg, db)
    window.resize(1366, 716)
    window.show()
    runtime = Runtime(tmp_path, cfg, db, window)
    saw_previews = saw_arrival = False
    runtime.start()
    try:
        deadline = monotonic() + 90
        while monotonic() < deadline:
            qt.processEvents()
            assert not window.system_fault, window.system_fault
            saw_previews |= all(not camera.image.isNull() for camera in window.live.cameras.values())
            saw_arrival |= bool(window.live.timeline.count and window.live.captures.records)
            if all(state == "Ended" for state in window.camera_states.values()):
                rows = db.history()
                if rows and rows[0]["report"]:
                    break
            sleep(.02)
        else:
            pytest.fail(f"Replay timed out. {window.camera_states}, {window.model_states}, {db.history()}")
        assert saw_previews and saw_arrival
        assert window.model_states["person"] == "Loaded"
        assert window.model_states["id_card"] == "Missing"
        assert "MODEL MISSING" in window.health.text()
        assert runtime.cameras.sequences == {name:16 for name in cfg['cameras']}
        assert not any(runtime.cameras.dropped.values())
    finally:
        runtime.stop()
        window.close()
        window.deleteLater()
        qt.processEvents()

    row, = db.history()
    assert row["status"] == "NO ENTRY" and row["compliance"] == "NOT APPLICABLE"
    assert row["count"] > 0 and row["cards"] == row["entries"] == row["exits"] == 0
    for person in db.get(row["id"])["persons"]:
        assert not person["card_path"] and not person["card_time"]
        evidence = db.directory / person["person_path"]
        assert evidence.is_file() and cv2.imread(str(evidence)) is not None
    pdf = (db.directory / row["report"]).read_bytes()
    assert pdf.startswith(b"%PDF-") and b"/Subtype /Image" in pdf and pdf.rstrip().endswith(b"%%EOF")
