import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDate, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabWidget

from database.database_manager import Database
from ui.alerts_page import AlertsPage
from ui.history_page import HistoryPage, SessionDetails


def example(db, day, result):
    sid = f"VLT-202611{day}-0001"
    stamp = f"2026-11-{day}T11:04:01+05:30"
    alert = dict(id=sid + "-a", session_id=sid, time=stamp, status="ALERT",
                 name="Card missed", remarks="Check capture", evidence="", person="P1")
    session = dict(id=sid, start=stamp, end=stamp, branch="Test", device_id="A", entries=0,
                   exits=0, occupied=0, status="COMPLETED", compliance=result,
                   persons=[dict(id="P1", arrived=stamp, person_path="sessions/p1.jpg",
                                 status="PENDING", card_path="", face_path="")],
                   events=[alert], crossings=[], alerts=[alert] if result == "NON-COMPLIANT" else [])
    db.save(session)
    return session


def test_history_and_alerts(tmp_path):
    app = QApplication.instance() or QApplication([])
    db = Database(tmp_path)
    opened, pdfs, csvs = [], [], []
    history = HistoryPage(db, opened.append, pdfs.append, csvs.append)
    history.setStyleSheet(next((Path(__file__).parents[1] / "ui" / "styles").glob("*.qss")).read_text())
    history.resize(1100, 635)
    history.show()
    app.processEvents()
    assert not history.csv.isEnabled() and not history.details.isEnabled()
    assert history.minimumSizeHint().width() <= 1100
    session = example(db, 22, "NON-COMPLIANT")
    example(db, 23, "COMPLIANT")
    history.refresh()
    assert history.table.rows.rowCount() == 2
    history.search.setText("20261122")
    history.status.setCurrentText("COMPLETED")
    history.compliance.setCurrentText("NON-COMPLIANT")
    history.alerts.setCurrentText("With alerts")
    history.end.setDate(QDate(2026, 11, 22))
    history.refresh()
    history.pdf.click()
    history.csv.click()
    assert pdfs == [session["id"]]
    assert [r["id"] for r in csvs[0]] == pdfs
    history.start.setDate(QDate(2026, 11, 23))
    history.refresh()
    assert history.table.rows.rowCount() == 0
    history.reset()
    assert history.table.rows.rowCount() == 2
    details = SessionDetails(session, opened.append, history)
    tabs = details.findChild(QTabWidget)
    tabs.setCurrentIndex(1)
    details.show()
    app.processEvents()
    table = tabs.currentWidget()
    for column in (2, 3, 4):
        pos = table.visualRect(table.rows.index(0, column)).center()
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert opened == ["sessions/p1.jpg"]
    details.close()
    history.close()
    alerts = AlertsPage(db)
    alerts.show()
    app.processEvents()
    assert "Check capture" in alerts.notes.toPlainText()
    alerts.search.setText("MISSING")
    assert not alerts.table.rows.items
    alerts.search.setText("card")
    assert len(alerts.table.rows.items) == 1
    alerts.close()
