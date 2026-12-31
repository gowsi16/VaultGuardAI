"""Each physical source owns a decoder. Test recordings share a playback clock."""
from contextlib import ExitStack
from datetime import datetime, timedelta
from time import monotonic
from threading import Event

from PySide6.QtCore import QThread

from .video_source import VideoSource


class StreamProgress:
    def __init__(self,timeout=5):
        self.timeout=timeout
        self.previous=None
        self.changed=None
        self.established=False

    def frozen(self,progress,now):
        if progress is None:return False
        if self.previous is None or progress!=self.previous:
            self.established=self.previous is not None
            self.previous=progress;self.changed=now
            return False
        return self.established and now-self.changed>=self.timeout


class FrozenStream(OSError):pass


def describe(image, fps, suffix=""):
    height, width = image.shape[:2]
    rate = f"{fps:.1f} FPS" if fps else "Measuring FPS"
    return f"{width} × {height}   •   {rate}{suffix}"


class CameraWorker(QThread):
    def __init__(self, receiver, name, camera, *, allow_direct_url=False):
        super().__init__()
        self.receiver, self.name, self.camera = receiver, name, camera
        self.allow_direct_url = allow_direct_url
        self.cancelled = Event()
        self.setObjectName(f"capture-{name}")

    def run(self):
        receiver, name, camera = self.receiver, self.name, self.camera
        stopping = StopSignal(receiver.stopping, self.cancelled)
        recorded = camera["type"] == "file"
        failures=0
        while not stopping.is_set():
            try:
                with VideoSource(camera, allow_direct_url=self.allow_direct_url) as source:
                    progress=StreamProgress(camera.get('freeze_seconds',5))
                    start = monotonic()
                    last_status = None
                    count = 0
                    while not stopping.is_set():
                        if recorded and stopping.wait(max(0, start + count / source.fps - monotonic())):
                            return
                        frame = source.read()
                        if frame is None:
                            if recorded and count:
                                receiver.connection(name, "Ended", "Recording finished")
                                return
                            raise OSError("Frame unavailable")
                        stamp = datetime.now().astimezone()
                        now = monotonic()
                        if progress.frozen(source.progression(),now):
                            raise FrozenStream()
                        failures=0
                        count += 1
                        fps = receiver.publish({name: frame}, stamp)[name]
                        if last_status is None or now - last_status >= 2:
                            receiver.connection(name, "Live", describe(frame, fps or source.fps))
                            last_status = now
            except Exception as exc:
                if stopping.is_set():
                    return
                # Backend exceptions can contain credentials, file names or camera URLs.
                info = ("Cannot read video. Check file and offset." if recorded else
                        "Camera unavailable. Check device, URL and credentials.")
                delay = min(60,camera["reconnect_seconds"]*2**min(failures,5))
                failures+=1
                receiver.connection(name, "Frozen" if isinstance(exc,FrozenStream) else "Offline", f"{info} Retrying in {delay:g} s.")
                if not camera.get('auto_reconnect', True):
                    return
                stopping.wait(delay)


class StopSignal:
    def __init__(self, global_stop, local_stop):
        self.global_stop, self.local_stop = global_stop, local_stop

    def is_set(self):
        return self.global_stop.is_set() or self.local_stop.is_set()

    def wait(self, seconds):
        until = monotonic() + seconds
        while not self.is_set() and monotonic() < until:
            self.local_stop.wait(min(.1, max(0, until-monotonic())))
        return self.is_set()


class PlaybackWorker(QThread):
    def __init__(self, receiver, cameras, inference_fps):
        super().__init__()
        self.receiver, self.cameras, self.inference_fps = receiver, cameras, inference_fps
        self.cancelled = Event()
        self.setObjectName("synchronized-playback")

    def run(self):
        try:
            with ExitStack() as sources:
                videos = {name: sources.enter_context(VideoSource(camera))
                          for name, camera in self.cameras.items()}
                self.replay(videos)
        except Exception:
            for name in self.cameras:
                self.receiver.connection(name, "Offline", "Cannot start video pair. Check both files and offsets.")

    def replay(self, videos):
        receiver = self.receiver
        fps = min(self.inference_fps, *(video.fps for video in videos.values()))
        origin = datetime.now().astimezone()
        tick = 0
        previous = None
        stopping = StopSignal(receiver.stopping, self.cancelled)
        while not stopping.is_set():
            elapsed = tick / fps
            pair = {name: video.at(elapsed) for name, video in videos.items()}
            if any(frame is None for frame in pair.values()):
                for name in videos:
                    if tick:
                        receiver.connection(name, "Ended", "Synchronized recording finished")
                    else:
                        receiver.connection(name, "Offline", "Check both recordings and time offsets.")
                return
            if previous is not None and stopping.wait(max(0, previous + 1 / fps - monotonic())):
                return
            previous = monotonic()
            receiver.consumed.clear()
            if stopping.is_set():
                return
            receiver.publish(pair, origin + timedelta(seconds=elapsed))
            if tick == 0:
                for name, source in videos.items():
                    info = describe(pair[name], source.fps, f" video   •   {fps:g} FPS sampling")
                    receiver.connection(name, "Live", info)
            # Wait for the inference consumer, even during model loading. Only
            # take() acknowledges a pair, so previews cannot advance playback.
            while not stopping.is_set() and not receiver.consumed.wait(.1):
                pass
            tick += 1
