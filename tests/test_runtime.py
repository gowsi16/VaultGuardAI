import time
import cv2
import numpy as np

from config import load_config
from database.database_manager import Database
from ui.main_window import MainWindow
from main import data_path
from core.runtime import Runtime


def test_dual_preview_no_weights(tmp_path, qt):
    cfg = load_config(tmp_path)
    cfg["system"]["video_mode"] = True
    for name, camera in cfg["cameras"].items():
        path = str(tmp_path / (name + ".avi"))
        writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 8, (96, 64))
        for i in range(8):
            writer.write(np.full((64, 96, 3), 25 * i, np.uint8))
        writer.release()
        camera.update(type="file", file=path)
    db = Database(data_path(tmp_path, cfg))
    assert db.directory == tmp_path.resolve() / "storage" / "video-tests"
    window = MainWindow(tmp_path, cfg, db)
    window.show()
    runtime = Runtime(tmp_path, cfg, db, window)
    runtime.start()
    try:
        deadline = time.monotonic() + 5
        while len(runtime.shown) != len(cfg['cameras']) and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(0.01)
        assert set(runtime.shown) == set(cfg['cameras'])
        assert all(not camera.image.isNull() for camera in window.live.cameras.values())
        assert db.get() is None
    finally:
        runtime.stop()
        window.close()
