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
        wait_for(app, lambda: len(status) == len(cfg['cameras']))
        assert status == {"entrance": "Offline", "vault": "Disabled", "branch": "Disabled"}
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
        wait_for(app, lambda: len(details) >= len(cfg['cameras']))
        assert sum(state=='Offline' for state,_ in details)>=2
        assert all(state in ("Offline","Disabled") and "secret" not in info for state, info in details)
    finally:
        manager.stop()


def test_direct_ip_camera_url_only_allowed_for_connection_test(monkeypatch):
    opened = []

    def fake_open(self, url, *args):
        opened.append(url)
        return False

    monkeypatch.setattr("cameras.video_source.probe_rtsp_sha256", lambda *_, **__: False)
    monkeypatch.setattr("cameras.video_source.cv2.VideoCapture.open", fake_open)
    camera = {
        "type": "ip",
        "url": "rtsp://admin:Admin@123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0",
        "timeout": 3.0,
    }
    with pytest.raises(ValueError, match="environment variable"):
        with VideoSource(camera):
            pass
    assert not opened
    with pytest.raises(OSError, match="Camera unavailable"):
        with VideoSource(camera, allow_direct_url=True):
            pass
    assert opened == ["rtsp://admin:Admin%40123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0"]


def test_independent_connect_disconnect_and_live_preview_without_leaks(tmp_path, monkeypatch, app, caplog):
    from database.database_manager import Database
    from core.runtime import Runtime
    from ui.main_window import MainWindow

    cfg = default_config()
    for cam in cfg["cameras"].values():
        cam["type"] = "disabled"
    db = Database(tmp_path / "storage")
    window = MainWindow(tmp_path, cfg, db)
    runtime = Runtime(tmp_path, cfg, db, window)
    window.show()
    window.navigate(8)
    window.configuration.setCurrentWidget(window.camera_page)

    opened_urls = []
    sample = np.full((64, 96, 3), 128, np.uint8)

    class FakeCapture:
        def __init__(self):
            self.opened = False

        def open(self, src, *args):
            opened_urls.append(str(src))
            self.opened = True
            return True

        def isOpened(self):
            return self.opened

        def get(self, *_):
            return 15.0

        def read(self):
            return (True, sample.copy()) if self.opened else (False, None)

        def release(self):
            self.opened = False

    monkeypatch.setattr("cameras.video_source.probe_rtsp_sha256", lambda *_, **__: False)
    monkeypatch.setattr("cameras.video_source.cv2.VideoCapture", FakeCapture)

    try:
        entrance = window.camera_page.cameras["entrance"]
        rtsp_url = "rtsp://admin:Secret@123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0"
        entrance.fields["url"].setText(rtsp_url)
        entrance.fields["url"].textEdited.emit(rtsp_url)

        # Test connection in background worker without freezing UI.
        entrance.test_button.click()
        wait_for(app, lambda: "connection successful" in entrance.feedback.text())
        assert "Secret" not in entrance.feedback.text()

        # Connect only entrance camera; vault stays disabled and independent.
        entrance.connect_button.click()
        wait_for(app, lambda: window.camera_states.get("entrance") == "Live" and not entrance.editor.canvas.image.isNull())
        assert window.camera_states.get("vault") in ("Offline", "Disabled")
        assert opened_urls and all(u == "rtsp://admin:Secret%40123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0" for u in opened_urls)

        # Disconnect clears preview cleanly.
        entrance.disconnect_button.click()
        wait_for(app, lambda: window.camera_states.get("entrance") == "Disconnected" and entrance.editor.canvas.image.isNull())
        assert "Secret" not in caplog.text
    finally:
        runtime.stop()
        window.close()


def test_rtsp_sha256_probe_and_auth_relay():
    import hashlib
    import re
    import socket
    import threading
    from cameras.rtsp_relay import RtspAuthRelay, build_rtsp_authorization, probe_rtsp_sha256

    seen_auth = []
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            srv.settimeout(0.2)
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(2)
            try:
                while not stop.is_set():
                    data = conn.recv(4096)
                    if not data:
                        break
                    text = data.decode("latin1", "replace")
                    m = re.search(r"CSeq:\s*(\d+)", text)
                    cseq = m.group(1) if m else "1"
                    method = text.split(" ", 1)[0]
                    if method == "OPTIONS":
                        conn.sendall(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n".encode())
                    elif method == "DESCRIBE":
                        if "Authorization:" not in text:
                            conn.sendall(
                                f"RTSP/1.0 401 Unauthorized\r\nCSeq: {cseq}\r\n"
                                'WWW-Authenticate: Digest realm="RTSP SERVER", nonce="abc123", algorithm="SHA-256", stale="FALSE"\r\n\r\n'
                                .encode()
                            )
                        else:
                            seen_auth.append(text)
                            uri = f"rtsp://127.0.0.1:{port}/cam/realmonitor?channel=1&subtype=0"
                            ha1 = hashlib.sha256(b"admin:RTSP SERVER:Admin@123").hexdigest()
                            ha2 = hashlib.sha256(f"DESCRIBE:{uri}".encode()).hexdigest()
                            expected = hashlib.sha256(f"{ha1}:abc123:{ha2}".encode()).hexdigest()
                            if f'response="{expected}"' in text:
                                sdp = (
                                    "v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=Test\r\n"
                                    "m=video 0 RTP/AVP 96\r\na=control:trackID=0\r\n"
                                )
                                conn.sendall(
                                    f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nContent-Type: application/sdp\r\n"
                                    f"Content-Length: {len(sdp)}\r\n\r\n{sdp}".encode()
                                )
                            else:
                                conn.sendall(f"RTSP/1.0 401 Unauthorized\r\nCSeq: {cseq}\r\n\r\n".encode())
                    elif method == "SETUP":
                        if "interleaved=" not in text:
                            conn.sendall(f"RTSP/1.0 461 Unsupported Transport\r\nCSeq: {cseq}\r\n\r\n".encode())
                        else:
                            conn.sendall(
                                f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nSession: S1\r\n"
                                "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n\r\n".encode()
                            )
                    elif method in ("PLAY", "TEARDOWN"):
                        conn.sendall(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nSession: S1\r\n\r\n".encode())
                        if method == "TEARDOWN":
                            break
            finally:
                conn.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        url = f"rtsp://admin:Admin%40123@127.0.0.1:{port}/cam/realmonitor?channel=1&subtype=0"
        assert probe_rtsp_sha256(url, timeout=1.0) is True
        assert probe_rtsp_sha256(f"rtsp://127.0.0.1:{port}/cam/realmonitor", timeout=1.0) is True

        # Verify relay authenticates DESCRIBE, rejects non-interleaved SETUP with 461, and accepts TCP SETUP.
        relay = RtspAuthRelay(url, timeout=1.0)
        try:
            assert "Admin" not in relay.local_url
            cli = socket.create_connection(("127.0.0.1", relay.local_port), timeout=2)
            cli.sendall(f"DESCRIBE {relay.local_url} RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
            resp = cli.recv(4096).decode("latin1")
            assert "200 OK" in resp and "m=video" in resp
            cli.sendall(f"SETUP {relay.local_url}/trackID=0 RTSP/1.0\r\nCSeq: 2\r\nTransport: RTP/AVP;unicast;client_port=5000-5001\r\n\r\n".encode())
            assert "461 Unsupported Transport" in cli.recv(4096).decode("latin1")
            cli.sendall(f"SETUP {relay.local_url}/trackID=0 RTSP/1.0\r\nCSeq: 3\r\nTransport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n\r\n".encode())
            assert "200 OK" in cli.recv(4096).decode("latin1")
            cli.close()
        finally:
            relay.close()
        assert len(seen_auth) == 1
        # Verify qop="auth" SHA-256 header generation too.
        hdr = build_rtsp_authorization(
            "DESCRIBE", f"rtsp://127.0.0.1:{port}/s", "admin", "Admin@123",
            ['Digest realm="R", nonce="N", algorithm="SHA-256", qop="auth"'], [0],
        )
        assert hdr and 'algorithm="SHA-256"' in hdr and "qop=auth" in hdr
    finally:
        stop.set()
        srv.close()
        t.join(timeout=2)
