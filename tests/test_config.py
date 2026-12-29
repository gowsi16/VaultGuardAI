import pytest

from config import (camera_url, load_config, normalize_camera_url,
                    parse_camera_url_parts, save_config, url_needs_protection)


def test_yaml_round_trip(tmp_path):
    settings = load_config(tmp_path)
    assert settings["system"]["empty_seconds"] == 5
    settings["system"]["branch"] = "Chennai"
    settings["roi"]["vault"]["reverse"] = True
    settings["roi"]["entrance"]["ignored"] = [[[0, 0], [1, 0], [1, 1]]]
    save_config(tmp_path, settings)
    assert load_config(tmp_path) == settings


def test_failed_save_preserves_previous_config(tmp_path, monkeypatch):
    cfg = load_config(tmp_path)
    cfg["system"]["device_id"] = "Station A"
    save_config(tmp_path, cfg)
    cfg["system"]["device_id"] = "Station B"

    def fail(*args):
        raise OSError

    monkeypatch.setattr("config.os.replace", fail)
    with pytest.raises(OSError):
        save_config(tmp_path, cfg)
    assert load_config(tmp_path)["system"]["device_id"] == "Station A"


def test_env_credentials(tmp_path, monkeypatch):
    cfg = load_config(tmp_path)
    camera = cfg["cameras"]["vault"]
    url = "rtsp://operator:secret@host/stream"
    camera.update(type="rtsp", url=url)
    with pytest.raises(ValueError, match="environment variable") as failure:
        save_config(tmp_path, cfg)
    assert "secret" not in str(failure.value)
    camera.update(url="${VAULT_RTSP}")
    monkeypatch.delenv("VAULT_RTSP", raising=False)
    with pytest.raises(ValueError, match="missing"):
        camera_url(camera)
    monkeypatch.setenv("VAULT_RTSP", url)
    assert camera_url(camera) == url
    save_config(tmp_path, cfg)
    assert "secret" not in (tmp_path / "storage" / "settings.yaml").read_text()


def test_normalize_and_parse_ip_camera_url(monkeypatch):
    raw = "rtsp://admin:Admin@123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0"
    expected = "rtsp://admin:Admin%40123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0"
    assert normalize_camera_url(raw) == expected
    assert normalize_camera_url(expected) == expected
    assert normalize_camera_url("rtsp://admin:Admin#123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0") == (
        "rtsp://admin:Admin%23123@192.168.29.219:554/cam/realmonitor?channel=1&subtype=0"
    )
    assert parse_camera_url_parts(raw) == {
        "scheme": "rtsp",
        "host": "192.168.29.219",
        "port": "554",
        "username": "admin",
        "password": "Admin@123",
        "stream": "/cam/realmonitor?channel=1&subtype=0",
    }
    assert url_needs_protection(raw)
    assert url_needs_protection("rtsp://192.168.29.219:554/cam/realmonitor?channel=1&subtype=0")
    assert not url_needs_protection("rtsp://192.168.29.219:554/live")

    cam = {"type": "ip", "url": raw}
    with pytest.raises(ValueError, match="environment variable"):
        camera_url(cam)
    assert camera_url(cam, allow_direct=True) == expected
    monkeypatch.setenv("IP_CAM_TEST", raw)
    assert camera_url({"type": "ip", "url": "${IP_CAM_TEST}"}) == expected


def test_removed_cameras_stay_deleted_across_reload(tmp_path):
    cfg = load_config(tmp_path)
    for name in ("branch", "vault"):
        cfg["cameras"].pop(name)
        cfg["roi"].pop(name)
    save_config(tmp_path, cfg)
    reloaded = load_config(tmp_path)
    assert set(reloaded["cameras"]) == {"entrance"}
    assert set(reloaded["roi"]) == {"entrance"}

    cfg["cameras"].pop("entrance")
    cfg["roi"].pop("entrance")
    with pytest.raises(ValueError, match="one and six"):
        save_config(tmp_path, cfg)


@pytest.mark.parametrize("section,key,value", [
    ("system", "inference_fps", 0),
    ("system", "video_mode", True),
    ("system", "retention_days", True),
    ("system", "blur_threshold", float("nan")),
    ("roi", "vault", {"line": [[0, 0], [0, 0]]}),
    ("roi", "entrance", {"ignored": [[[0, 0], [0.5, 0.6], [1.01, 1]]]}),
    ("models", "face", {"confidence": -1}),
    ("cameras", "entrance", {"type": "file", "file": "https://example.org/stream"}),
])
def test_bad_values(tmp_path, section, key, value):
    cfg = load_config(tmp_path)
    if isinstance(value, dict):
        cfg[section][key].update(value)
    else:
        cfg[section][key] = value
    with pytest.raises(ValueError):
        save_config(tmp_path, cfg)
