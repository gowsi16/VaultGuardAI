from copy import deepcopy

from PySide6.QtGui import QImage
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QInputDialog,
                               QMessageBox, QPushButton)
from config import load_config
from database.database_manager import Database
from ui.main_window import MainWindow


def test_navigation(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    db = Database(tmp_path / "storage")
    window = MainWindow(tmp_path, load_config(tmp_path), db)
    window.resize(1366, 716)
    window.show()
    app.processEvents()
    assert window.width() <= 1366 and window.height() <= 716
    assert "MISSING" in window.health.text()
    def unexpected_prompt(*args):
        raise AssertionError("Navigation and settings must open without a password")
    monkeypatch.setattr(QInputDialog, "getText", unexpected_prompt)
    assert not any("administrator" in b.text().lower() for b in window.findChildren(QPushButton))
    assert [b.text().strip() for b in window.buttons] == ['Live Monitoring', 'Evidence', 'Reports', 'Configuration']
    for i in range(4):
        window.navigate(i)
        app.processEvents()
        assert window.stack.currentIndex() == i
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)
    cfg = deepcopy(window.cfg)
    cfg["system"]["branch"] = "Test location"
    window.save(cfg)
    assert load_config(tmp_path)["system"]["branch"] == "Test location"
    assert not (db.directory / "admin.json").exists()
    window.close()


def test_evidence_and_exports_without_password(tmp_path, monkeypatch):
    db = Database(tmp_path / "storage")
    window = MainWindow(tmp_path, load_config(tmp_path), db)
    def unexpected_prompt(*args):
        raise AssertionError("No administrator dialog is expected")
    monkeypatch.setattr(QInputDialog, "getText", unexpected_prompt)
    relative = "sessions/example/face.jpg"
    (db.directory / relative).parent.mkdir(parents=True)
    picture = QImage(64, 64, QImage.Format_RGB32)
    picture.fill(0xff225544)
    assert picture.save(str(db.directory / relative))
    opened = []
    monkeypatch.setattr(QDialog, "exec", lambda dialog: opened.append(dialog.windowTitle()))
    window.open_evidence(relative)
    window.open_evidence("../other.jpg")
    assert len(opened) == 1 and "face.jpg" in opened[0]
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (args[2], ""))
    requests = []
    window.export_requested.connect(lambda kind, data, path: requests.append(kind))
    window.export_pdf("example")
    window.export_csv([])
    assert requests == ["pdf", "csv"]
    with db.connect() as conn:
        actions = [row[0] for row in conn.execute("SELECT action FROM audit_logs ORDER BY id")]
    assert actions == ["EVIDENCE_VIEW", "EXPORT_PDF", "EXPORT_CSV"]
    window.close()
