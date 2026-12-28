import pytest

from config import camera_url, load_config, save_config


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
