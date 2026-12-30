"""Factory YAML files and an atomic, local-only snapshot of operator settings."""
from copy import deepcopy
import math
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import yaml


SECTIONS = {"system": "default", "cameras": "cameras", "models": "models", "roi": "roi",
            "card_capture": "card_capture"}
CAMERA_TYPES = ("usb", "rtsp", "ip", "file", "disabled")
RESOLUTIONS = ([1280, 720], [1920, 1080], [2560, 1440], [3840, 2160])
SYSTEM_LIMITS = {
    "confirmation_seconds": (0.1, 300.0),
    "empty_seconds": (0.1, 600.0),
    "inactivity_seconds": (1.0, 86400.0),
    "remaining_seconds": (1.0, 86400.0),
    "track_loss_seconds": (0.1, 60.0),
    "retention_days": (1, 3650),
    "inference_fps": (1, 60),
    "stable_seconds": (0.0, 30.0),
    "blur_threshold": (0.0, 100000.0),
    "capture_frames": (2, 300),
    "track_high_thresh": (0.0, 1.0),
    "track_low_thresh": (0.0, 1.0),
    "new_track_thresh": (0.0, 1.0),
    "match_thresh": (0.0, 1.0),
    "track_buffer": (1, 900),
    "crossing_frames": (1, 60),
    "hysteresis": (0.0, 0.49),
    "min_movement": (0.0, 1.0),
}
_ENVIRONMENT = re.compile(r"\$\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def _read(path):
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError(f"Cannot read {path.name}. Check file access and YAML syntax.") from None
    if not isinstance(data, dict):
        raise ValueError(f"Expected a settings mapping in {path.name}.")
    return data


def _merge(base, update, dynamic=False):
    for key, value in update.items():
        if key not in base:
            if dynamic:
                base[key] = value
                continue
            raise ValueError("Unknown field in configuration.")
        if isinstance(base[key], dict):
            if not isinstance(value, dict):
                raise ValueError(f"Invalid section {key}.")
            if dynamic:
                # A camera's regions are a complete record, not a union with old shapes.
                base[key] = value
            else:
                _merge(base[key], value, key in ('cameras', 'roi'))
        else:
            base[key] = value


def default_config():
    directory = Path(__file__).resolve().parent
    cfg = {section: _read(directory / f"{name}.yaml") for section, name in SECTIONS.items()}
    for name, camera in cfg['cameras'].items():
        for key, value in dict(ai_fps=cfg['system']['inference_fps'], timeout=3.0, auto_reconnect=True, name=name,
                               substream_url='',preview_resolution=[1280,720],inference_resolution=640,recording_fps=5,vertical_flip=False).items():
            camera.setdefault(key, value)
    return cfg


def load_config(root: Path):
    cfg = default_config()
    directory = Path(root) / "config"
    if directory.resolve() != Path(__file__).resolve().parent:
        for section, name in SECTIONS.items():
            path = directory / f"{name}.yaml"
            if path.exists():
                _merge(cfg[section], _read(path), section in ('cameras', 'roi'))
    snapshot = Path(root) / "storage" / "settings.yaml"
    if snapshot.exists():
        saved = _read(snapshot)
        if isinstance(saved.get("cameras"), dict) and isinstance(saved.get("roi"), dict):
            base_cam = deepcopy(default_config()["cameras"]["entrance"])
            cfg["cameras"] = {
                name: {**deepcopy(base_cam), **cam} if isinstance(cam, dict) else cam
                for name, cam in saved["cameras"].items()
            }
            cfg["roi"] = deepcopy(saved["roi"])
            saved = {k: v for k, v in saved.items() if k not in ("cameras", "roi")}
        if saved:
            _merge(cfg, saved)
    validate_config(cfg)
    return cfg


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def save_config(root: Path, cfg: dict):
    cfg = {k: v for k, v in cfg.items() if k != '_phase2'}
    validate_config(cfg)
    _atomic_write(Path(root) / "storage" / "settings.yaml",
                  yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True))


def _encode_userinfo(value: str) -> str:
    decoded = unquote(value)
    if decoded != value and quote(decoded, safe="") == value:
        return value
    return quote(value, safe="")


def _split_camera_url(url: str):
    text = str(url).strip()
    if not text or "://" not in text:
        raise ValueError("Expected a valid RTSP or HTTP camera URL.")
    scheme, rest = text.split("://", 1)
    scheme = scheme.lower()
    if scheme not in ("rtsp", "rtsps", "http", "https"):
        raise ValueError("Expected a valid RTSP or HTTP camera URL.")

    rebuilt = f"{scheme}://{rest}"
    parsed = None
    try:
        candidate = urlsplit(rebuilt)
        if candidate.hostname:
            _ = candidate.port
            parsed = candidate
    except ValueError:
        parsed = None

    if parsed is None:
        slash_idx = rest.find("/")
        authority = rest if slash_idx == -1 else rest[:slash_idx]
        suffix = "" if slash_idx == -1 else rest[slash_idx:]
        if "@" in authority:
            userinfo, hostport = authority.rsplit("@", 1)
            if ":" in userinfo:
                user, pwd = userinfo.split(":", 1)
                auth = f"{_encode_userinfo(user)}:{_encode_userinfo(pwd)}@"
            else:
                auth = f"{_encode_userinfo(userinfo)}@"
            rebuilt = f"{scheme}://{auth}{hostport}{suffix}"
            try:
                parsed = urlsplit(rebuilt)
                _ = parsed.port
            except ValueError:
                raise ValueError("Expected a valid RTSP or HTTP camera URL.") from None
        else:
            raise ValueError("Expected a valid RTSP or HTTP camera URL.") from None

    if not parsed.hostname or parsed.port == 0:
        raise ValueError("Expected a valid RTSP or HTTP camera URL.")
    if any(any(c.isspace() for c in part) for part in (parsed.hostname, parsed.path, parsed.query, parsed.fragment)):
        raise ValueError("Expected a valid RTSP or HTTP camera URL.")
    return parsed


def url_needs_protection(url: str) -> bool:
    parsed = _split_camera_url(url)
    return parsed.username is not None or parsed.password is not None or bool(parsed.query) or bool(parsed.fragment)


def normalize_camera_url(url: str) -> str:
    parsed = _split_camera_url(url)
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    if parsed.port is not None:
        host = f"{host}:{parsed.port}"
    if parsed.username is not None:
        user = _encode_userinfo(parsed.username)
        if parsed.password is not None:
            auth = f"{user}:{_encode_userinfo(parsed.password)}@"
        else:
            auth = f"{user}@"
    elif parsed.password is not None:
        auth = f":{_encode_userinfo(parsed.password)}@"
    else:
        auth = ""
    normalized = urlunsplit((parsed.scheme, f"{auth}{host}", parsed.path, parsed.query, parsed.fragment))
    _validate_url(normalized, secret=True)
    return normalized


def parse_camera_url_parts(url: str) -> dict:
    parsed = _split_camera_url(url)
    default_ports = {"rtsp": 554, "rtsps": 322, "http": 80, "https": 443}
    stream = parsed.path or "/"
    if parsed.query:
        stream += f"?{parsed.query}"
    if parsed.fragment:
        stream += f"#{parsed.fragment}"
    return {
        "scheme": parsed.scheme,
        "host": parsed.hostname,
        "port": str(parsed.port or default_ports[parsed.scheme]),
        "username": unquote(parsed.username or ""),
        "password": unquote(parsed.password or ""),
        "stream": stream,
    }


def _validate_url(url, *, secret=False):
    try:
        parsed = urlsplit(url)
        if not parsed.hostname or parsed.scheme not in ("rtsp", "rtsps", "http", "https"):
            raise ValueError
        if parsed.port == 0 or any(c.isspace() for c in url):
            raise ValueError
    except ValueError:
        raise ValueError("Expected a valid RTSP or HTTP camera URL.") from None
    if not secret and (parsed.username is not None or parsed.query or parsed.fragment):
        raise ValueError("Use a full URL in an environment variable, e.g. ${VAULT_CAMERA}, "
                         "for credentials or query parameters.")


def camera_url(camera, *, allow_direct=False):
    """Resolve the complete URL only at stream-open time. Do not persist or log it."""
    url = camera["url"]
    if url.startswith('vault-secret:'):
        from services.credentials import CredentialStore
        url = CredentialStore().load(url.removeprefix('vault-secret:'))
        url = normalize_camera_url(url)
        _validate_url(url, secret=True)
        return url
    match = _ENVIRONMENT.fullmatch(url)
    if match:
        url = os.environ.get(match[1])
        if not url:
            raise ValueError(f"Camera environment variable {match[1]} is missing.")
        url = normalize_camera_url(url)
    elif allow_direct:
        url = normalize_camera_url(url)
        _validate_url(url, secret=True)
        return url
    _validate_url(url, secret=bool(match))
    return url


def _range(name, value, lower, upper):
    expected = (int,) if type(lower) is int else (int, float)
    if type(value) not in expected or not lower <= value <= upper:
        raise ValueError(f"{name} must be between {lower} and {upper}.")


def _text(name, value, length=4096, required=False):
    if (not isinstance(value, str) or len(value) > length or
            not value.isprintable() or (required and not value.strip())):
        raise ValueError(f"Invalid {name}. Use up to {length} printable characters.")


def _points(name, points):
    if not isinstance(points, list) or len(points) < 2:
        raise ValueError(f"Draw at least two points for {name}.")
    for point in points:
        if not isinstance(point, list) or len(point) != 2:
            raise ValueError(f"Invalid point in {name}.")
        for coord in point:
            _range(name, coord, 0.0, 1.0)
    if len(set(map(tuple, points))) < len(points):
        raise ValueError(f"Duplicate points in {name}.")
    if name in ("line", "entry_line", "exit_line", "direction"):
        if len(points) != 2 or math.dist(*points) < 0.01:
            raise ValueError(f"Draw the {name.replace('_', ' ')} with two distinct endpoints.")
    else:
        area = sum(x * v - y * u for (x, y), (u, v) in zip(points, points[1:] + points[:1]))
        if abs(area) < 0.0001:
            raise ValueError(f"Draw a polygon enclosing an area for {name}.")


def _check_structure(reference, cfg):
    if not isinstance(cfg, dict) or reference.keys() != cfg.keys():
        raise ValueError("Unexpected or missing configuration fields.")
    for key, value in reference.items():
        if isinstance(value, dict):
            _check_structure(value, cfg[key])
        elif key in {"developer_mode", "video_mode", "overlay", "flip", "reverse", "enabled"} and type(cfg[key]) is not bool:
            raise ValueError(f"{key} must be true or false.")


def validate_config(cfg: dict):
    try:
        _validate_config(cfg)
    except (TypeError, AttributeError, KeyError):
        raise ValueError("Missing or invalid configuration fields. Check your YAML.") from None


def _validate_config(cfg):
    cfg = {k: v for k, v in cfg.items() if k != '_phase2'}
    reference = default_config()
    if set(cfg) != set(reference):
        raise ValueError('Unexpected or missing configuration sections.')
    _check_structure(reference['system'], cfg['system'])
    _check_structure(reference['models'], cfg['models'])
    card = cfg['card_capture']
    if set(card) != set(reference['card_capture']) or card['mode'] not in ('contour', 'reference'):
        raise ValueError('Invalid card capture settings.')
    _range('Minimum card size', card['minimum_size'], 24, 500)
    _range('Card aspect tolerance', card['aspect_tolerance'], 0.1, 1.0)
    _range('Card sharpness', card['sharpness_threshold'], 0.0, 100000.0)
    _range('Card stability', card['stability_seconds'], 0.0, 30.0)
    if not isinstance(card['references'], list) or len(card['references']) > 20:
        raise ValueError('Configure at most 20 card references.')
    for reference_path in card['references']:
        _text('Card reference', reference_path, 300, required=True)
        path = Path(reference_path)
        if path.is_absolute() or '..' in path.parts or path.suffix.lower() not in ('.jpg', '.jpeg', '.png'):
            raise ValueError('Card references must be local images in the application directory.')
    if set(cfg['cameras']) != set(cfg['roi']):
        raise ValueError('Every camera requires its own regions.')
    if not 1 <= len(cfg['cameras']) <= 6:
        raise ValueError('Configure between one and six cameras.')
    for name, camera in cfg['cameras'].items():
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', name):
            raise ValueError('Camera IDs require letters, numbers, underscores or hyphens.')
        extra = {'ai_fps', 'timeout', 'auto_reconnect', 'name','substream_url','preview_resolution','inference_resolution','recording_fps','vertical_flip','zone_id','count_category'}
        _check_structure({k:v for k,v in reference['cameras']['entrance'].items() if k not in extra}, {k:v for k,v in camera.items() if k not in extra})
        if 'ai_fps' in camera:
            _range('AI FPS', camera['ai_fps'], 1, 60)
        if 'timeout' in camera:
            _range('Connection timeout', camera['timeout'], 0.25, 120.0)
        if 'auto_reconnect' in camera and type(camera['auto_reconnect']) is not bool:
            raise ValueError('Automatic reconnection must be true or false.')
        if 'name' in camera:
            _text('Camera name', camera['name'], 100, required=True)
        if camera.get('substream_url'):
            url=camera['substream_url']
            if not url.startswith('vault-secret:') and not _ENVIRONMENT.fullmatch(url):_validate_url(url)
        if 'inference_resolution' in camera:_range('Inference resolution',camera['inference_resolution'],320,1920)
        if 'recording_fps' in camera:_range('Recording FPS',camera['recording_fps'],1,30)
        if 'vertical_flip' in camera and type(camera['vertical_flip']) is not bool:raise ValueError('Vertical flip must be true or false.')
        if 'preview_resolution' in camera and camera['preview_resolution'] not in RESOLUTIONS:raise ValueError('Unsupported preview resolution.')
        if camera.get('zone_id'):
            _text('Zone ID', camera['zone_id'], 100)
        if camera.get('count_category') is not None and camera['count_category'] not in ('inside', 'outside', 'exclude'):
            raise ValueError('Invalid camera count category.')
    system = cfg["system"]
    if set(cfg["models"]) != {"person", "face", "id_card", "door"}:
        raise ValueError("Missing or unexpected AI model configuration.")
    for key in ("branch", "device_id"):
        _text(key, system[key], 80, required=True)
    for name, limits in SYSTEM_LIMITS.items():
        _range(name, system[name], *limits)
    if system["track_low_thresh"] > system["track_high_thresh"]:
        raise ValueError("The low tracking threshold must not exceed the high threshold.")
    for name, camera in cfg["cameras"].items():
        source = camera["type"]
        if source not in CAMERA_TYPES or camera["resolution"] not in RESOLUTIONS:
            raise ValueError(f"Invalid {name} camera type or resolution.")
        if camera["rotation"] not in (0, 90, 180, 270):
            raise ValueError(f"Invalid {name} camera rotation.")
        _range("USB index", camera["index"], 0, 256)
        _range("FPS", camera["fps"], 1, 120)
        _range("Reconnect interval", camera["reconnect_seconds"], 0.25, 3600)
        _range("Video offset", camera["offset_seconds"], 0.0, 86400.0)
        _text("video file", camera["file"], required=source == "file")
        if "://" in camera["file"]:
            raise ValueError("Choose a local file for recorded video.")
        url = camera["url"]
        _text("camera URL", url, required=source in ("rtsp", "ip"))
        if url.startswith('vault-secret:'):
            from services.credentials import _name
            _name(url.removeprefix('vault-secret:'))
        elif url and not _ENVIRONMENT.fullmatch(url):
            _validate_url(url)
        if system["video_mode"] and source not in ('file', 'disabled'):
            raise ValueError("Select a video file for each camera in synchronized video mode.")
    for name, model in cfg["models"].items():
        _text(f"{name} model path", model["path"], required=model["enabled"])
        if "://" in model["path"]:
            raise ValueError("Select a local model path.")
        if model["backend"] not in ("cpu", "openvino"):
            raise ValueError(f"Invalid backend for {name}.")
        _range("Model confidence", model["confidence"], 0.0, 1.0)
        _range("IoU", model["iou"], 0.0, 1.0)
        _range("Inference image size", model["imgsz"], 32, 4096)
        _range("Minimum detection size", model["min_size"], 1, 4096)
    for shapes in cfg["roi"].values():
        for name, value in shapes.items():
            if name == "ignored":
                if not isinstance(value, list):
                    raise ValueError("Ignored regions must be a list of polygons.")
                for polygon in value:
                    _points(name, polygon)
            elif name != "reverse":
                _points(name, value)
