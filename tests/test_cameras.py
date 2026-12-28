import os
import time
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from cameras.camera_manager import CameraManager
from cameras.video_source import VideoSource, local_video
from config import default_config


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def wait_for(app, predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.005)
    pytest.fail("Camera worker did not deliver the expected result")


def clip(path, fps, length):
    codec = "MJPG" if path.suffix == ".avi" else "mp4v"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*codec), fps, (96, 64))
    assert writer.isOpened()
    try:
        for i in range(length):
            frame = np.full((64, 96, 3), i * 10, np.uint8)
            frame[:16, :16] = 255
            writer.write(frame)
    finally:
        writer.release()
    return str(path)


def recordings(tmp_path):
    cfg = default_config()
    cfg["system"].update(video_mode=True, inference_fps=10)
    cfg["cameras"]["entrance"].update(type="file", file=clip(tmp_path / "a.avi", 20, 12),
                                      offset_seconds=.1, rotation=90)
    cfg["cameras"]["vault"].update(type="file", file=clip(tmp_path / "b.mp4", 10, 4), flip=True)
    return cfg


def test_recordings_share_media_clock_and_wait_for_inference(tmp_path, app):
    manager = CameraManager(recordings(tmp_path))
    status = {}
    manager.status.connect(lambda name, state, _: status.update({name: state}))
    manager.start()
    try:
        wait_for(app, lambda: len(status) == 2)
        assert status == {"vault": "Live", "entrance": "Live"}
        time.sleep(.22)
        assert manager.latest("entrance")[0] == manager.latest("vault")[0] == 1
        for k in range(4):
            wait_for(app, lambda: manager.stats()["vault"]["queue"])
            batch = manager.take()
            n1, time1, frame1 = batch["entrance"]
            n2, time2, frame2 = batch["vault"]
            assert n1 == n2 == k + 1
            if not k:
                first = time1
            assert time1 == time2 and time1.utcoffset() is not None
            assert (time1 - first).total_seconds() == pytest.approx(k / 10)
            assert frame1.shape == (96, 64, 3) and frame2.shape == (64, 96, 3)
            assert frame1[6, -7].mean() > 230 and frame2[6, -7].mean() > 230
            assert abs(frame1[38, 30].mean() - (k + 1) * 20) < 6
            assert abs(frame2[38, 30].mean() - k * 10) < 6
        wait_for(app, lambda: list(status.values()) == ["Ended", "Ended"])
        assert not manager.take()
        assert all(stat["dropped"] == 0 for stat in manager.stats().values())
    finally:
        manager.stop()


def test_unconsumed_pair_does_not_block_shutdown(tmp_path, app):
    manager = CameraManager(recordings(tmp_path))
    manager.start()
    try:
        wait_for(app, lambda: manager.latest("entrance") is not None)
    finally:
        manager.stop()
    assert not manager.workers and not manager.take()


def test_independent_reconnect_and_disable(tmp_path, app):
    cfg = default_config()
    source = tmp_path / "a.avi"
    cfg["cameras"]["entrance"].update(type="file", file=str(source), reconnect_seconds=.25)
    cfg["cameras"]["vault"]["type"] = "disabled"
    manager = CameraManager(cfg)
    status = {}
    manager.status.connect(lambda name, state, _: status.update({name: state}))
    manager.start()
    try:
        wait_for(app, lambda: len(status) == 2)
        assert status == {"entrance": "Offline", "vault": "Disabled"}
        clip(source, 10, 22)
        wait_for(app, lambda: status["entrance"] == "Live" and manager.stats()["entrance"]["dropped"] > 0)
        assert list(manager.take()) == ["entrance"]
    finally:
        manager.stop()
    assert manager.latest("entrance") is None


def test_live_frames_coalesce_and_disconnect_clears_pending():
    manager = CameraManager(default_config())
    for i in range(3):
        manager.publish({"vault": np.array([i])}, datetime.now().astimezone())
    assert manager.stats()["vault"]["dropped"] == 2
    assert manager.take()["vault"][2][0] == 2
    assert not manager.take()
    manager.publish({"vault": np.array([4])}, datetime.now().astimezone())
    manager.connection("vault", "Offline", "Disconnected")
    assert not manager.take() and manager.latest("vault") is None


def test_video_must_be_local_and_offset_in_range(tmp_path):
    with pytest.raises(ValueError):
        local_video("https://invalid.invalid/clip.avi")
    cfg = recordings(tmp_path)
    camera = cfg["cameras"]["entrance"]
    camera["offset_seconds"] = 2
    with pytest.raises(ValueError), VideoSource(camera):
        pass


def test_camera_exception_is_sanitized(monkeypatch, app):
    def fail(self):
        raise OSError("Stream failed user:secret@camera")

    monkeypatch.setattr(VideoSource, "_open", fail)
    cfg = default_config()
    cfg["cameras"]["entrance"]["type"] = "ip"
    cfg["cameras"]["vault"]["type"] = "rtsp"
    manager = CameraManager(cfg)
    details = []
    manager.status.connect(lambda name, state, info: details.append((state, info)))
    manager.start()
    try:
        wait_for(app, lambda: len(details) == 2)
        assert all(state == "Offline" and "secret" not in info for state, info in details)
    finally:
        manager.stop()
