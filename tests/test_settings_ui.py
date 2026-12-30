import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMessageBox, QPushButton

from config import default_config, load_config, save_config
from database.database_manager import Database
from database.enterprise import EnterpriseStore
from services.credentials import CredentialStore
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


def test_direct_ip_camera_url_protects_credentials_on_save_and_test(app, tmp_path, monkeypatch):
    store = CredentialStore(tmp_path / "credentials")
    monkeypatch.setattr("services.credentials.CredentialStore", lambda: store)
    saved = []
    page = CameraSettings(default_config(), saved.append)
    entrance = page.cameras["entrance"]
    entrance.fields["type"].setCurrentIndex(entrance.fields["type"].findData("ip"))
    main_url = "rtsp://admin:Admin@123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0"
    sub_url = "rtsp://admin:Admin@123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=1"
    entrance.fields["url"].setText(main_url)
    entrance.fields["substream_url"].setText(sub_url)

    tested = []
    page.test_requested.connect(lambda name, cfg: tested.append((name, cfg)))
    page.test_camera()
    assert len(tested) == 1
    assert tested[0][0] == "entrance"
    assert tested[0][1]["url"] == "rtsp://admin:Admin%40123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0"
    assert tested[0][1]["substream_url"] == "rtsp://admin:Admin%40123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=1"

    page.apply.click()
    assert not page.error.isVisible()
    assert saved[0]["cameras"]["entrance"]["type"] == "ip"
    assert saved[0]["cameras"]["entrance"]["url"] == "vault-secret:entrance"
    assert saved[0]["cameras"]["entrance"]["substream_url"] == "vault-secret:entrance_substream"
    save_config(tmp_path, saved[0])
    yaml_text = (tmp_path / "storage" / "settings.yaml").read_text(encoding="utf-8")
    assert "Admin" not in yaml_text and "192.168.29.219" not in yaml_text
    assert store.load("entrance") == "rtsp://admin:Admin%40123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0"
    assert store.load("entrance_substream") == "rtsp://admin:Admin%40123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=1"
    page.close()


def test_single_rtsp_url_show_hide_save_and_restore(app, tmp_path, monkeypatch):
    store = CredentialStore(tmp_path / "credentials")
    monkeypatch.setattr("services.credentials.CredentialStore", lambda: store)
    db = Database(tmp_path / "db")
    cfg = default_config()
    ent_store = EnterpriseStore(db)
    ent_store.seed(cfg)

    saved = []
    page = CameraSettings(cfg, saved.append, store=ent_store)
    page.show()
    entrance = page.cameras["entrance"]
    vault = page.cameras["vault"]

    # Manual credentials dialog workflow is replaced by single RTSP URL field with Show/Hide.
    assert not hasattr(entrance, "credentials")
    assert not any("Configure protected RTSP" in b.text() for b in page.findChildren(QPushButton))
    assert entrance.fields["url"].echoMode() == QLineEdit.Password
    entrance.url_toggle.click()
    assert entrance.fields["url"].echoMode() == QLineEdit.Normal and entrance.url_toggle.text() == "Hide"
    entrance.url_toggle.click()
    assert entrance.fields["url"].echoMode() == QLineEdit.Password and entrance.url_toggle.text() == "Show"

    # Editing an rtsp:// URL auto-switches from usb/disabled to rtsp and updates tab name.
    url = "rtsp://admin:Admin%40123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0"
    entrance.fields["name"].setText("Main Gate")
    entrance.fields["url"].setText(url)
    entrance.fields["url"].textEdited.emit(url)
    assert entrance.fields["type"].currentData() == "rtsp"
    assert any(b.text() == "Main Gate" for b in page.buttons.buttons())

    # Swapping zones between cameras works cleanly and persists to EnterpriseStore.
    entrance.fields["zone_id"].setCurrentIndex(entrance.fields["zone_id"].findData("vault"))
    vault.fields["zone_id"].setCurrentIndex(vault.fields["zone_id"].findData("entrance"))

    connected = []
    disconnected = []
    page.connect_requested.connect(lambda name, c: connected.append((name, c)))
    page.disconnect_requested.connect(disconnected.append)
    entrance.connect_button.click()
    assert len(connected) == 1 and connected[0][0] == "entrance"
    assert connected[0][1]["url"] == url
    vault.disconnect_button.click()
    assert disconnected == ["vault"]

    entrance.save_button.click()
    assert not page.error.isVisible()
    assert saved[0]["cameras"]["entrance"]["url"] == "vault-secret:entrance"
    assert saved[0]["cameras"]["entrance"]["name"] == "Main Gate"
    assert saved[0]["cameras"]["entrance"]["zone_id"] == "vault"
    assert saved[0]["cameras"]["vault"]["zone_id"] == "entrance"
    save_config(tmp_path, saved[0])
    ent_store.assign_camera_zones(
        {k: v.get("zone_id", "") for k, v in saved[0]["cameras"].items() if "zone_id" in v},
        {k: v.get("type") != "disabled" for k, v in saved[0]["cameras"].items()},
    )
    page.close()

    # Restart simulation: load config and EnterpriseStore and restore masked RTSP URL & zone.
    restored_cfg = load_config(tmp_path)
    restored_page = CameraSettings(restored_cfg, lambda *_: None, store=EnterpriseStore(db))
    re_entrance = restored_page.cameras["entrance"]
    assert re_entrance.fields["name"].text() == "Main Gate"
    assert re_entrance.fields["zone_id"].currentData() == "vault"
    assert re_entrance.fields["url"].echoMode() == QLineEdit.Password
    assert re_entrance.fields["url"].text() == url
    assert restored_page.cameras["vault"].fields["zone_id"].currentData() == "entrance"
    restored_page.close()


def test_duplicate_zone_selection_rejected(app):
    saved = []
    page = CameraSettings(default_config(), saved.append)
    page.show()
    page.cameras["vault"].fields["zone_id"].setCurrentIndex(
        page.cameras["vault"].fields["zone_id"].findData("entrance")
    )
    page.apply.click()
    assert not saved
    assert page.error.isVisible() and "zone" in page.error.text().lower()
    page.close()


def test_remove_camera_option_and_no_phase2_labels(app, tmp_path, monkeypatch):
    from ui.main_window import MainWindow

    cred_store = CredentialStore(tmp_path / "credentials")
    monkeypatch.setattr("services.credentials.CredentialStore", lambda: cred_store)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)

    cfg = default_config()
    cfg["cameras"]["vault"].update(type="rtsp", url=cred_store.save("vault", "rtsp://user:pass@127.0.0.1:554/v"))
    db = Database(tmp_path / "storage")
    window = MainWindow(tmp_path, cfg, db)
    window.show()
    try:
        assert not any(
            "PHASE 2" in lbl.text() or "V2.0" in lbl.text()
            for lbl in window.findChildren(QLabel)
        )
        page = window.camera_page
        window.navigate(3)
        window.configuration.setCurrentWidget(page)
        app.processEvents()
        disconnected = []
        page.disconnect_requested.connect(disconnected.append)

        # Remove branch and vault cameras using per-camera Remove Camera button.
        page.cameras["branch"].remove_button.click()
        page.cameras["vault"].remove_button.click()
        assert disconnected == ["branch", "vault"]
        assert list(page.cameras) == ["entrance"]
        assert len(page.tab_buttons) == 1

        # Refuses to remove the last remaining camera.
        page.cameras["entrance"].remove_button.click()
        assert list(page.cameras) == ["entrance"]
        assert page.error.isVisible() and "At least one camera" in page.error.text()

        # Save persists deletion across reload and cleans up EnterpriseStore + CredentialStore.
        page.cameras["entrance"].save_button.click()
        reloaded = load_config(tmp_path)
        assert list(reloaded["cameras"]) == ["entrance"]
        assert [c["id"] for c in window.enterprise.store.configs("configured_cameras")] == ["entrance"]
        assert not (tmp_path / "credentials" / "vault.dpapi").exists()
    finally:
        window.close()
