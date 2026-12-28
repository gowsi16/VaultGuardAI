import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QFont, QFontDatabase, QImage
from PySide6.QtWidgets import QApplication, QToolButton

from ui.dashboard import Dashboard


@pytest.fixture
def dashboard(tmp_path):
    app = QApplication.instance() or QApplication([])
    if os.name == "nt" and not QFontDatabase.families():
        for name in ("segoeui.ttf", "segoeuib.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / name))
        app.setFont(QFont("Segoe UI", 10))
    calls = []
    widget = Dashboard({"system": {"overlay": True}}, calls.append,
                       tmp_path, lambda action, path: calls.append((action, path)))
    widget.setStyleSheet((Path(__file__).resolve().parents[1] / "ui/styles/app.qss").read_text())
    widget.resize(1080, 600)
    widget.show()
    app.processEvents()
    yield widget, calls
    widget.close()
    widget.deleteLater()
    app.processEvents()


def activity():
    now = "2026-12-24T10:30:01+05:30"
    return {"id": "VLT-20261224-0001", "start": now, "entries": 2, "exits": 1,
            "persons": [{"id": f"P{n}", "status": "PENDING", "person_path": "test.jpg",
                         "card_path": "test.jpg", "face_path": ""} for n in range(1, 5)],
            "events": [{"id": str(n), "name": f"Person {n} ID card captured", "time": now,
                        "status": "DONE", "evidence": "test.jpg"} for n in range(20)]}


def test_camera_and_increments(dashboard):
    view, calls = dashboard
    assert view.workflow.text() == "SYSTEM READY"
    view.grab()
    view.set_camera("entrance", "Live", "1280×720")
    frame = np.full((720, 1280, 3), 80, np.uint8)
    view.set_frame("entrance", frame, [(15, 40, 300, 400, "P1")])
    session = activity()
    state = dict(session=session, visible=1, duration=3662, occupied=900,
                 instruction="One person exited.\nOne person remaining inside.", workflow="IN PROGRESS")
    view.update_state(state)
    QApplication.processEvents()
    assert view.minimumSizeHint().width() <= 1080
    assert view.minimumSizeHint().height() <= 600
    assert view.values[2].text() == "01:01:02"
    assert view.values[3].text() == "00:15:00"
    assert [m.value.text() for m in view.metrics] == ["4", "4", "0", "2", "1", "1"]
    assert view.cameras["entrance"].visible == 1
    view.grab()
    first = view.timeline.feed.item(0)
    assert view.timeline.count == 20
    session["events"].append(dict(session["events"][-1], name="Count mismatch", id="21", status="ALERT"))
    view.update_state(state)
    assert view.timeline.count == 21 and view.timeline.feed.item(0) is first
    view.timeline.feed.itemDoubleClicked.emit(first)
    assert calls == ["test.jpg"]
    view.set_camera("entrance", "Offline")
    assert view.cameras["entrance"].image.isNull()
    view.update_state({})
    assert view.timeline.feed.count() == 0 and not view.captures.rows


def test_thumbnail_toggle_audit_and_session_reset(dashboard, tmp_path):
    view, calls = dashboard
    jpg = QImage(80, 72, QImage.Format_RGB32)
    jpg.fill(0xFF0099CC)
    assert jpg.save(str(tmp_path / "test.jpg"))
    session = activity()
    view.update_state({"session": session})
    panel = view.captures
    assert not calls and not panel.toggle.isChecked()
    assert panel.toggle.text() == "Show images"
    panel.toggle.click()
    assert panel.toggle.isChecked() and panel.toggle.text() == "Hide images"
    assert calls == [("View thumbnail", "test.jpg")] * 8
    panel.rows["P1"][1].findChild(QToolButton).click()
    assert calls[-1] == "test.jpg"
    view.update_state({"session": session})
    assert len(calls) == 9
    panel.toggle.click()
    assert not panel.rows["P1"][1].findChild(QToolButton).isEnabled()
    assert panel.toggle.text() == "Show images"
    panel.toggle.click()
    assert len(calls) == 17
    view.update_state({"session": dict(session, id="VLT-20261224-0002")})
    assert not panel.toggle.isChecked()
    assert not panel.rows["P1"][1].findChild(QToolButton).isEnabled()
    assert len(calls) == 17
    view.update_state({})
    assert not panel.toggle.isEnabled()
