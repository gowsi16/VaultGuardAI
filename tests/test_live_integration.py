from datetime import datetime, timedelta

import cv2
import numpy as np
import pytest

from config import default_config
from core.session_service import SessionService
from database.database_manager import Database
from inference.inference_worker import Observation
from services.notification_service import NotificationService
from ui.main_window import MainWindow


def test_worker_timeline_and_persistent_evidence(tmp_path, qt):
    cfg = default_config()
    cfg["system"]["empty_seconds"] = 0.5
    db = Database(tmp_path / "storage")
    window = MainWindow(tmp_path, cfg, db)
    notify = NotificationService(window)
    service = SessionService(cfg, db)
    service.changed.connect(notify.update)
    frame = np.full((240, 520, 3), 72, dtype=np.uint8)
    at = datetime.now().astimezone()
    try:
        service.initialize()
        for i, y in enumerate([72, 160, 180, 190, 90, 75, 75, 60]):
            state = service.cycle({"vault": Observation(at + timedelta(seconds=i / 4), frame,
                                                        tracks={8: (90, 10, 180, y)})})
            qt.processEvents()
        s = state["session"]
        assert s["status"] == "COMPLETED"
        assert window.live.timeline.count == len(s["events"])
        assert window.live.metrics[3].value.text() == "1"
        assert notify.latest
        assert len(db.alerts()) == 1
        for event in db.get(s["id"])["crossings"]:
            assert cv2.imread(str(db.directory / event["evidence"])).shape == frame.shape
        assert db.get() is None
    finally:
        service.stop()
        window.close()


@pytest.mark.parametrize("during_inference", [True, False])
def test_incomplete_video_never_resumes_as_live(tmp_path, qt, during_inference):
    cfg = default_config()
    cfg["cameras"]["vault"].update(type="file", file="fixture.avi")
    db = Database(tmp_path / "video-tests")
    service = SessionService(cfg, db)
    frame = np.full((240, 520, 3), 72, dtype=np.uint8)
    try:
        service.initialize()
        at = datetime.now().astimezone()
        for i, y in enumerate([72, 160, 180]):
            if during_inference and i == 2:
                service.interrupt("vault", "Ended")
            service.cycle({"vault": Observation(at + timedelta(seconds=i / 4), frame,
                                                tracks={8: (90, 10, 180, y)})})
        if not during_inference:
            service.interrupt("vault", "Ended")
        service.cycle({})
        assert db.history()[0]["entries"] == 1
        assert db.get() is None
        assert db.history()[0]["status"] == "INTERRUPTED"
        assert db.history()[0]["exits"] == 0
    finally:
        service.stop()
