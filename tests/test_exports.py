import csv
from services.exports import ExportQueue
from tests.test_sessions import Pair


def test_export_closed_and_recover_queued_report(tmp_path):
    pair = Pair(tmp_path / "private")
    sid = pair.present()
    pair.enter(41)
    pair.leave(41)
    pair.finish(sid)
    folder = pair.db.directory
    assert pair.db.history()[0]["report"] is None
    exporter = ExportQueue(pair.db)
    exporter.resume()
    exporter.requested("csv", pair.db.history(), str(tmp_path / "list.csv"))
    exporter.requested("pdf", sid, str(tmp_path / "export.pdf"))
    exporter.stop()
    target = folder / "reports" / f"{sid}.pdf"
    assert (tmp_path / "export.pdf").read_bytes().startswith(b"%PDF")
    assert target.read_bytes().startswith(b"%PDF")
    assert pair.db.history()[0]["report"] == f"reports/{sid}.pdf"
    with (tmp_path / "list.csv").open(encoding="utf-8-sig") as stream:
        row = next(csv.DictReader(stream))
    assert row["id"] == sid and row["compliance"] == "COMPLIANT"
    assert "report" not in row


def test_failure_keeps_report_pending(tmp_path, monkeypatch):
    pair = Pair(tmp_path)
    sid = pair.present()
    pair.repeat(25)
    def denied(*args):
        raise PermissionError
    monkeypatch.setattr("services.exports.generate_pdf", denied)
    exporter = ExportQueue(pair.db)
    exporter.automatic(sid)
    exporter.stop()
    assert pair.db.history()[0]["report"] is None
