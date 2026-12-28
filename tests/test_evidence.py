from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import threading

import cv2
import numpy as np
import pytest

from core.state_machine import begin
from database.database_manager import Database
from services.evidence_service import EvidenceService


SID = "VLT-20261224-0001"
IMAGE = np.random.default_rng(42).integers(0, 256, (180, 320, 3), dtype=np.uint8)


@pytest.fixture
def service(tmp_path):
    service = EvidenceService(Database(tmp_path / "private"))
    yield service
    service.close()


def test_local_jpeg_and_audit(service, monkeypatch):
    threads = []
    encode = cv2.imencode

    def observed(*args):
        threads.append(threading.current_thread())
        return encode(*args)

    monkeypatch.setattr(cv2, "imencode", observed)
    relative = service.save(SID, "P1_card", IMAGE)
    assert relative == f"sessions/{SID}/P1_card.jpg"
    assert threads and threads[0] is not threading.current_thread()
    path = service.db.directory / relative
    assert cv2.imread(str(path)).shape == IMAGE.shape
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0
        assert path.parent.stat().st_mode & 0o077 == 0
    with service.db.connect() as conn:
        row = conn.execute("SELECT action,reference FROM audit_logs").fetchone()
    assert tuple(row) == ("EVIDENCE_SAVED", relative)


def test_atomic_replace_failure_leaves_previous_file(service, monkeypatch):
    path = service.db.directory / service.save(SID, "P1_person", IMAGE)
    previous = path.read_bytes()

    def fail(*args):
        raise OSError("test")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        service.save(SID, "P1_person", 255 - IMAGE)
    assert path.read_bytes() == previous
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize("sid,stem", [("..", "P1"), ("../bad", "P1"), (SID, "a/b"),
                                      (SID, "x\\y"), (SID, "C:bad"), (SID, "x.jpg")])
def test_unsafe_components(service, sid, stem):
    with pytest.raises(ValueError):
        service.save(sid, stem, IMAGE)


def _session(db, age, status):
    at = datetime.now(timezone.utc) - timedelta(days=age)
    sid = db.next_id(at)
    session = begin(sid, at, dict(branch="Test", device_id="123"), False)
    session["status"] = status
    if status != "ACTIVE":
        session["end"] = at.isoformat()
    db.save(session)
    return sid


def test_retention_preserves_open_recent_and_exported_files(service, tmp_path):
    db = service.db
    old = _session(db, 120, "COMPLETED")
    no_entry = _session(db, 100, "NO ENTRY")
    active = _session(db, 130, "ACTIVE")
    recent = _session(db, 1, "COMPLETED")
    paths = {sid: db.directory / service.save(sid, "P1_person", IMAGE)
             for sid in (old, no_entry, active, recent)}
    report = db.directory / "reports" / f"{old}.pdf"
    report.parent.mkdir()
    report.write_bytes(b"report")
    export = tmp_path / "copy.pdf"
    export.write_bytes(b"copy")
    db.mark_report(old, export)
    extra = paths[old].parent / "export.csv"
    extra.write_bytes(b"data")
    with pytest.raises(ValueError):
        service.retain(0)
    assert service.retain(90) == 2
    assert service.retain(90) == 0
    assert export.exists() and extra.exists() and not report.exists()
    for sid in (old, no_entry):
        assert not paths[sid].exists() and db.get(sid) is None
    for sid in (active, recent):
        assert paths[sid].exists() and db.get(sid)
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM audit_logs WHERE action='RETENTION_PURGED'").fetchone()[0] == 2


def test_link_refused_without_following(service, tmp_path, monkeypatch):
    sid = _session(service.db, 120, "COMPLETED")
    outside = tmp_path / "unmanaged"
    outside.mkdir()
    evidence = outside / "P1_card.jpg"
    evidence.write_bytes(b"external")
    link = service.db.directory / "sessions" / sid
    link.parent.mkdir()
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        # Standard Windows accounts may lack symlink privileges. Exercise the same
        # guard through a reparse-point stat result without changing OS privileges.
        import stat
        from types import SimpleNamespace
        original = Path.lstat
        link.mkdir()

        def lstat(path):
            if path == link:
                return SimpleNamespace(st_mode=stat.S_IFDIR,
                                       st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)

        monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(ValueError):
        service.save(sid, "P1_card", IMAGE)
    assert service.retain(90) == 0
    assert service.db.get(sid) and evidence.read_bytes() == b"external"


def test_closed_worker_does_not_accept_writes(service):
    service.close()
    with pytest.raises(RuntimeError):
        service.save(SID, "P1_person", IMAGE)
