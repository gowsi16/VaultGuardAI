"""Serialize JPEG writes and retention under the private database directory."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import re
import stat
import tempfile

import cv2


_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,100}")


def _component(value):
    if not isinstance(value, str) or not _NAME.fullmatch(value) or Path(value).is_reserved():
        raise ValueError("Unsafe evidence path component.")
    return value


def _safe(path):
    """Reject links, including broken links and Windows directory junctions."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if (stat.S_ISLNK(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("Linked storage paths are not supported.")
    return path


class EvidenceService:
    def __init__(self, db):
        self.db = db
        self.root = db.directory
        self._worker = ThreadPoolExecutor(1, thread_name_prefix="evidence")

    def save(self, sid, stem, image):
        """Return a relative path only after the complete JPEG has been published."""
        return self._worker.submit(self._write, sid, stem, image).result()

    def submit(self, sid, stem, image):
        return self._worker.submit(self._write,sid,stem,image.copy())

    def save_video(self, sid, stem, samples):
        return self._worker.submit(self._video, sid, stem, samples).result()

    def _video(self, sid, stem, samples):
        import numpy as np
        _component(sid); _component(stem)
        if len(samples) < 2:
            raise ValueError('Not enough observed frames to record evidence.')
        directory = _safe(_safe(self.root) / 'sessions')
        directory.mkdir(mode=0o700, exist_ok=True)
        target = _safe(directory / sid); target.mkdir(mode=0o700, exist_ok=True)
        path = _safe(target / (stem + '.avi'))
        temporary = target / (stem + '_pending.avi')
        first = cv2.imdecode(np.frombuffer(samples[0][1], np.uint8), cv2.IMREAD_COLOR)
        height, width = first.shape[:2]
        elapsed = (samples[-1][0]-samples[0][0]).total_seconds()
        fps = max(.1, (len(samples)-1)/max(.01, elapsed))
        writer = cv2.VideoWriter(str(temporary), cv2.VideoWriter_fourcc(*'MJPG'), fps, (width, height))
        try:
            if not writer.isOpened(): raise OSError('Video encoder unavailable.')
            for _, encoded in samples:
                frame = cv2.imdecode(np.frombuffer(encoded, np.uint8), cv2.IMREAD_COLOR)
                writer.write(cv2.resize(frame, (width, height)))
        finally:
            writer.release()
        os.replace(temporary, path)
        relative = path.relative_to(self.root).as_posix()
        self.db.audit('VIDEO_EVIDENCE_SAVED', relative)
        return relative

    def _write(self, sid, stem, image):
        _component(sid)
        _component(stem)
        try:
            directory = _safe(_safe(self.root) / "sessions")
            directory.mkdir(mode=0o700, exist_ok=True)
            target = _safe(directory / sid)
            target.mkdir(mode=0o700, exist_ok=True)
            path = _safe(target / f"{stem}.jpg")
            if image is None or not image.size or image.ndim != 3 or image.shape[2] != 3:
                raise ValueError("Expected a nonempty BGR frame.")
            ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])
            if not ok:
                raise OSError("JPEG encoding failed.")
            fd, temporary = tempfile.mkstemp(dir=target)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(encoded)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                Path(temporary).unlink(missing_ok=True)
            relative = path.relative_to(self.root).as_posix()
            self.db.audit("EVIDENCE_SAVED", relative)
            return relative
        except Exception as exc:
            logging.error("Evidence unavailable for session %s (%s)", sid, type(exc).__name__)
            raise

    def retain(self, days: int):
        if type(days) is not int or days < 1:
            raise ValueError("Retention must be at least one day.")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        return self._worker.submit(self._purge, cutoff).result()

    def _purge(self, cutoff):
        removed = 0
        with self.db.connect() as conn:
            expired = conn.execute('SELECT e.id,e.path FROM evidence_records e WHERE e.available=1 AND julianday(e.time)<julianday(?) '
                'AND NOT EXISTS (SELECT 1 FROM visits v WHERE v.journey_id=e.journey_id AND v.exit IS NULL)', (cutoff.isoformat(),)).fetchall()
        for record in expired:
            relative = Path(record['path'])
            if relative.is_absolute() or '..' in relative.parts or len(relative.parts) != 3 or relative.parts[0] != 'sessions':
                continue
            path = _safe(_safe(_safe(self.root) / 'sessions') / relative.parts[1]) / relative.parts[2]
            _safe(path).unlink(missing_ok=True)
            with self.db.connect() as conn:
                conn.execute('UPDATE evidence_records SET available=0 WHERE id=?', (record['id'],))
            self.db.audit('EVIDENCE_RETENTION_EXPIRED', record['id'])
        for sid in self.db.expired(cutoff):
            try:
                _component(sid)
                session = self.db.get(sid)
                if (not session or session["status"] not in ("COMPLETED", "NO ENTRY", "INTERRUPTED") or
                        not session.get("end") or datetime.fromisoformat(session["end"]) >= cutoff):
                    continue
                self._remove_files(sid)
                self.db.delete_closed(sid)
                self.db.audit("RETENTION_PURGED", sid)
                removed += 1
            except (OSError, ValueError, TypeError, KeyError) as exc:
                # Leave the DB row in place if storage cleanup needs another attempt.
                logging.warning("Retention skipped a session (%s)", type(exc).__name__)
        if removed:
            logging.info("Retention removed %d closed sessions.", removed)
        return removed

    def _remove_files(self, sid):
        # Never follow an export path from the journal or recursively delete a folder.
        sessions = _safe(_safe(self.root) / "sessions")
        directory = _safe(sessions / sid)
        reports = _safe(self.root / "reports")
        report = _safe(reports / f"{sid}.pdf")
        images = []
        if directory.exists():
            images = [_safe(path) for path in directory.iterdir()
                      if path.suffix == ".jpg" and _NAME.fullmatch(path.stem)]
        for image in images:
            image.unlink(missing_ok=True)
        report.unlink(missing_ok=True)
        if directory.exists() and not any(directory.iterdir()):
            directory.rmdir()

    def close(self):
        self._worker.shutdown(wait=True)
