import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from config import default_config
from ui.camera_settings import CameraSettings
from ui.model_settings import ModelSettings
from ui.system_settings import SystemSettings


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("page_class", (CameraSettings, ModelSettings, SystemSettings))
def test_round_trip_without_mutation(app, page_class):
    cfg = default_config()
    saved = []
    page = page_class(cfg, saved.append)
    page.setStyleSheet((Path(__file__).parents[1] / "ui/styles/app.qss").read_text())
    page.resize(1100, 635)
    page.show()
    app.processEvents()
    assert not page.grab().isNull()
    page.apply.click()
    assert saved == [cfg]
    assert saved[0] is not cfg
    assert saved[0]["roi"] is not cfg["roi"]
    page.close()


def test_ignore_and_reset(app):
    cfg = default_config()
    saved = []
    page = CameraSettings(cfg, saved.append)
    page.resize(1100, 635)
    page.show()
    app.processEvents()
    page.set_frame("entrance", np.zeros((600, 300, 3), dtype=np.uint8))
    page.set_camera("entrance", "Live", "300 × 600 at 30 fps")
    entrance = page.cameras["entrance"]
    assert "30 fps" in entrance.status.text()
    editor = entrance.editor
    canvas = editor.canvas
    assert canvas.bounds().width() / canvas.bounds().height() == pytest.approx(.5)
    editor.add_region()
    page.apply.click()
    assert not saved and page.error.isVisible()
    for point in [(0.2, 0.1), (0.8, 0.1), (0.2, 0.3)]:
        QTest.mouseClick(canvas, Qt.LeftButton, pos=canvas.screen(point).toPoint())
    page.apply.click()
    assert len(saved[0]["roi"]["entrance"]["ignored"][0]) == 3
    assert not cfg["roi"]["entrance"]["ignored"]
    editor.remove_region()
    editor.redraw()
    assert editor.shapes["entrance"] == []
    editor.reset()
    assert editor.shapes == cfg["roi"]["entrance"]
    page.close()


def test_synchronized_camera_inputs_and_crossing_line(app):
    saved = []
    page = CameraSettings(default_config(), saved.append)
    page.mode.click()
    page.apply.click()
    assert not saved
    for name, camera in page.cameras.items():
        assert camera.fields["type"].currentData() == "file"
        camera.fields["file"].setText(name + ".mp4")
    page.buttons.button(1).click()
    editor = page.cameras["vault"].editor
    editor.selector.setCurrentIndex(editor.selector.findData("line"))
    editor.reverse.click()
    editor.redraw()
    for point in [(0.1, 0.4), (0.8, 0.4)]:
        QTest.mouseClick(editor.canvas, Qt.LeftButton, pos=editor.canvas.screen(point).toPoint())
    page.apply.click()
    assert saved[0]["system"]["video_mode"]
    assert saved[0]["roi"]["vault"]["reverse"]
    assert saved[0]["roi"]["vault"]["line"][0] == pytest.approx([.1, .4], abs=.01)
    page.close()


def test_model_status_and_validation(app):
    saved = []
    page = ModelSettings(default_config(), saved.append)
    page.set_status("id_card", "Missing")
    assert page.status["id_card"].text() == "MODEL MISSING"
    page.fields["track_low_thresh"].setValue(.98)
    page.apply.click()
    assert not saved
    page.fields["track_low_thresh"].setValue(.2)
    page.apply.click()
    assert saved[0]["system"]["track_low_thresh"] == .2
    page.close()
