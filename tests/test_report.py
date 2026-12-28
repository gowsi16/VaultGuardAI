from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from PySide6.QtCore import QSize
from PySide6.QtPdf import QPdfDocument

from core.alert_manager import alert
from core.event_manager import record
from core.state_machine import begin, new_person
from database.database_manager import Database
from services.evidence_service import EvidenceService
from services.report_service import generate_pdf


def sample(db, status="COMPLETED"):
    time = datetime(2026, 12, 24, 10, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    s = begin(db.next_id(time), time, {"branch": "North <HQ> & Operations", "device_id": "VLT-01"}, False)
    sid = s["id"]
    record(s, time, "Session created")
    image = np.full((160, 96, 3), (42, 174, 30), dtype=np.uint8)
    service = EvidenceService(db)
    try:
        photo = service.save(sid, "P1_person", image)
    finally:
        service.close()
    p = new_person("P1", time)
    p.update(person_path=photo, card_path="sessions/other/card.jpg", card_time=time.isoformat(),
             face_path=f"sessions/{sid}/face.jpg", face_time=time.isoformat(), status="DONE")
    s["persons"].append(p)
    record(s, time, "Person 1 detected", person=p["id"], evidence=photo)
    for n, (direction, occupancy) in enumerate((("ENTRY", 1), ("EXIT", 0))):
        if n and status != "COMPLETED":
            break
        at = time + timedelta(seconds=2 + n * 13)
        event = record(s, at, direction, person="V11", evidence=photo)
        s["crossings"].append(dict(id=event["id"], session_id=sid, time=at.isoformat(), track=11,
                                   direction=direction, occupancy=occupancy, reliable=True,
                                   stay=13 if n else None, evidence=photo))
    end = time + timedelta(seconds=20)
    s.update(status=status, entries=1, exits=int(status == "COMPLETED"),
             observed_at=end.isoformat(), end=None if status == "ACTIVE" else end.isoformat(),
             compliance={"ACTIVE": "IN PROGRESS", "COMPLETED": "COMPLIANT",
                         "INTERRUPTED": "REVIEW REQUIRED"}[status],
             occupied=13 if status == "COMPLETED" else 0,
             occupied_since=None if status == "COMPLETED" else s["crossings"][0]["time"])
    db.save(s)
    return s


def contents(path):
    doc = QPdfDocument(None)
    assert doc.load(str(path)) == QPdfDocument.Error.None_
    pages = []
    for i in range(doc.pageCount()):
        pages.append(doc.getAllText(i).text())
        assert not doc.render(i, QSize(595, 842)).isNull()
    doc.close()
    return pages


def test_generate_report_and_missing_evidence(tmp_path, qt):
    db = Database(tmp_path / "video-tests")
    s = sample(db)
    target = tmp_path / "reports" / "session.pdf"
    generate_pdf(db, s["id"], target)
    pages = contents(target)
    assert len(pages) >= 2
    assert all("VaultGuardAI" in p and "VIDEO TEST" in p for p in pages)
    text = " ".join(" ".join(pages).split())
    for value in ("Vault activity report", "North <HQ> & Operations", s["id"], "COMPLIANT",
                  "SOP checklist", "Activity timeline", "Evidence register", "Individual stay",
                  "00:00:13", "00:00:20", "Image unavailable", "No alerts recorded"):
        assert value in text
    assert text.count("Image unavailable") == 2
    assert b"/Subtype /Image" in target.read_bytes()


@pytest.mark.parametrize("status", ["ACTIVE", "INTERRUPTED"])
def test_partial_reports_do_not_invent_exit_times(tmp_path, qt, status):
    db = Database(tmp_path)
    s = sample(db, status)
    path = generate_pdf(db, s["id"], tmp_path / "test.pdf")
    text = " ".join(contents(path))
    assert status in text and "VIDEO TEST" not in text
    assert "00:00:18" in text and "00:00:20" in text
    assert "Individual stay" not in text


def test_paginated_journal_and_unreliable_stay(tmp_path, qt):
    db = Database(tmp_path)
    s = sample(db)
    end = datetime.fromisoformat(s["end"])
    for i in reversed(range(70)):
        record(s, end + timedelta(seconds=i), f"Check {i:02d}", remarks="Review <status> & notes")
    s["crossings"][-1].update(reliable=False, stay=12345)
    alert(s, end, "Tracking interrupted")
    s.update(compliance="REVIEW REQUIRED")
    db.save(s)
    pages = contents(generate_pdf(db, s["id"], tmp_path / "long.pdf"))
    text = " ".join(pages)
    assert len(pages) > 3 and "REVIEW REQUIRED" in text and "Tracking interrupted" in text
    assert text.index("Check 00") < text.index("Check 69")
    assert "Uncertain" in text and "03:25:45" not in text


def test_atomic_failure_preserves_prior_file(tmp_path, monkeypatch):
    db = Database(tmp_path / "test")
    s = sample(db)
    path = tmp_path / "report.pdf"
    path.write_bytes(b"original")

    def fail(stream, *_):
        stream.write(b"partial")
        raise OSError

    monkeypatch.setattr("services.report_service._build", fail)
    with pytest.raises(OSError):
        generate_pdf(db, s["id"], path)
    assert path.read_bytes() == b"original" and len(list(tmp_path.iterdir())) == 2
