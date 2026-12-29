"""OpenCV source lifecycle. Credentials exist only during the stream open call."""
import math
import os
from pathlib import Path
import sys

# Set before initializing FFmpeg. Its diagnostics may include the full stream URL.
os.environ["OPENCV_LOG_LEVEL"] = "SILENT"
os.environ["OPENCV_FFMPEG_LOGLEVEL"] = "-8"
os.environ.pop("OPENCV_FFMPEG_DEBUG", None)

from urllib.parse import urlsplit

import cv2

from cameras.rtsp_relay import RtspAuthRelay, probe_rtsp_sha256
from config import camera_url

if hasattr(cv2, "setLogLevel"):
    cv2.setLogLevel(0)
ROTATION = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}


def local_video(filename):
    if "://" in filename or filename.startswith(("//", "\\\\")):
        raise ValueError("Choose a local .mp4 or .avi recording.")
    path = Path(filename).resolve()
    if (str(path).startswith(("//", "\\\\")) or path.suffix.lower() not in (".mp4", ".avi")
            or not path.is_file()):
        raise ValueError("Choose a local .mp4 or .avi recording.")
    return str(path)


class VideoSource:
    def __init__(self, camera, *, allow_direct_url=False):
        self.camera = camera
        self.kind = camera["type"]
        self.allow_direct_url = allow_direct_url
        self.cap = cv2.VideoCapture()
        self._relay = None
        self.fps = 0
        self.index = -1

    def __enter__(self):
        try:
            self._open()
            return self
        except Exception:
            self.close()
            raise

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.cap.release()
        if self._relay is not None:
            self._relay.close()
            self._relay = None

    def _open(self):
        c, cap = self.camera, self.cap
        if self.kind == "file":
            cap.open(local_video(c["file"]), cv2.CAP_FFMPEG)
        elif self.kind in ("ip", "rtsp"):
            stream=dict(c,url=c.get('substream_url') or c['url'])
            resolved_url = camera_url(stream, allow_direct=self.allow_direct_url)
            timeout_s = float(c.get('timeout', 3))
            parsed = urlsplit(resolved_url)
            if parsed.scheme == "rtsp" and (parsed.username is not None or parsed.password is not None):
                if probe_rtsp_sha256(resolved_url, timeout=timeout_s):
                    self._relay = RtspAuthRelay(resolved_url, timeout=timeout_s)
                    resolved_url = self._relay.local_url
            timeout_ms = int(timeout_s * 1000)
            cap.open(resolved_url, cv2.CAP_FFMPEG, [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout_ms,
                cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout_ms,
            ])
        elif self.kind == "usb":
            backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_V4L2
            if not cap.open(c["index"], backend) and sys.platform == "win32":
                cap.open(c["index"], cv2.CAP_MSMF)
            if cap.isOpened():
                width, height = c["resolution"]
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
                cap.set(cv2.CAP_PROP_FPS, c["fps"])
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not cap.isOpened():
            raise OSError("Camera unavailable")
        fps = cap.get(cv2.CAP_PROP_FPS)
        self.fps = fps if math.isfinite(fps) and 0 < fps < 1000 else 0
        if self.kind == "file":
            if not self.fps:
                raise ValueError("Recording has no usable frame rate.")
            offset = self._frame_number(0)
            count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
            if count > 0 and offset >= count:
                raise ValueError("Recording offset exceeds video length.")
            if offset and not cap.set(cv2.CAP_PROP_POS_FRAMES, offset):
                raise OSError("Cannot seek to the video offset.")
            self.index = offset - 1

    def _frame_number(self, seconds):
        return math.floor((self.camera["offset_seconds"] + seconds) * self.fps + 1e-7)

    def at(self, seconds):
        """Grab intervening frames without converting them to full BGR images."""
        target = self._frame_number(seconds)
        while self.index + 1 < target:
            if not self.cap.grab():
                return None
            self.index += 1
        return self.read()

    def read(self):
        success, frame = self.cap.read()
        if not success or frame is None or not frame.size:
            return None
        self.index += 1
        angle = self.camera["rotation"]
        if angle:
            frame = cv2.rotate(frame, ROTATION[angle])
        if self.camera["flip"]:
            frame = cv2.flip(frame, 1)
        if self.camera.get('vertical_flip'):
            frame=cv2.flip(frame,0)
        return frame

    def progression(self):
        """Decoder presentation timestamp when exposed; zero alone is not evidence of a freeze."""
        prop=getattr(cv2,'CAP_PROP_PTS',None)
        if prop is None or self.kind not in ('rtsp','ip'):return None
        value=self.cap.get(prop)
        return value if math.isfinite(value) and value>0 else None
