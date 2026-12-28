"""Asynchronous report spool. Unfinished automatic exports are discovered on restart."""
from concurrent.futures import ThreadPoolExecutor
import csv
import logging
import os
from pathlib import Path
import re
import tempfile

from PySide6.QtCore import QObject, Signal, Slot

from services.report_service import generate_pdf

COLUMNS = ("id", "start", "end", "status", "compliance", "count", "cards", "faces",
           "entries", "exits", "alert_count")


def export_csv(rows, path):
    """Only export history fields, excluding internal storage paths."""
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=COLUMNS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


class ExportQueue(QObject):
    failed = Signal(str)
    saved = Signal(str)

    def __init__(self, db):
        super().__init__()
        self.db = db
        self.worker = ThreadPoolExecutor(1, thread_name_prefix="reports")

    def resume(self):
        self.worker.submit(self._recover)

    def _recover(self):
        try:
            with self.db.connect() as conn:
                ids = [row[0] for row in conn.execute(
                    "SELECT id FROM sessions WHERE end IS NOT NULL AND report IS NULL")]
            for sid in ids:
                self._save("pdf", sid, None)
        except Exception as exc:
            logging.error("Report recovery failed (%s)", type(exc).__name__)
            self.failed.emit("Report recovery failed. Check the reports directory.")

    @Slot(str)
    def automatic(self, sid):
        self.worker.submit(self._save, "pdf", sid, None)

    @Slot(str, object, str)
    def requested(self, kind, data, filename):
        path = Path(filename)
        if path.suffix.lower() != "." + kind:
            path = Path(str(path) + "." + kind)
        self.worker.submit(self._save, kind, data, path)

    def _save(self, kind, data, path):
        automatic = path is None
        try:
            if automatic:
                if not re.fullmatch(r"VLT-[0-9]{8}-[0-9]{4,}", data):
                    raise ValueError("Invalid session ID")
                directory = self.db.directory / "reports"
                if directory.resolve() != directory:
                    raise ValueError("Invalid report directory")
                directory.mkdir(mode=0o700, exist_ok=True)
                path = directory / (data + ".pdf")
            if kind == "pdf":
                generate_pdf(self.db, data, path)
                self.db.audit("AUTOMATIC_REPORT" if automatic else "REPORT_EXPORTED", data)
                if automatic:
                    self.db.mark_report(data, path.relative_to(self.db.directory).as_posix())
            elif kind == "csv":
                export_csv(data, path)
            else:
                raise ValueError("Unsupported format")
            if not automatic:
                self.saved.emit(f"{kind.upper()} exported to {path.name}")
        except Exception as exc:
            logging.error("Report write failed (%s)", type(exc).__name__)
            self.failed.emit("Export failed. Check permissions, available disk space and the destination file.")

    def stop(self):
        self.worker.shutdown()
