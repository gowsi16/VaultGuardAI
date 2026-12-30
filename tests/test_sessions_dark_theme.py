from PySide6.QtWidgets import QTableView, QTableWidget

from config import default_config
from database.database_manager import Database
from ui.main_window import MainWindow


def test_all_session_tabs_use_dark_tables_with_empty_and_populated_history(qt, tmp_path):
    cfg = default_config()
    db = Database(tmp_path / 'data')
    window = MainWindow(tmp_path, cfg, db)
    try:
        window.show()
        window.navigate(2)
        qt.processEvents()
        assert window.sessions_page.count() == 4
        for index in range(4):
            window.sessions_page.setCurrentIndex(index)
            qt.processEvents()
            page = window.sessions_page.currentWidget()
            assert page.findChildren(QTableView) or page.findChildren(QTableWidget)
        assert window.monitoring_history.table.rows.rowCount() == 0
        session_id = db.next_monitoring_id(__import__('datetime').datetime.now().astimezone())
        now = __import__('datetime').datetime.now().astimezone()
        db.start_monitoring_session(session_id, now)
        db.end_monitoring_session(session_id, now)
        window.monitoring_history.refresh()
        assert window.monitoring_history.table.rows.rowCount() == 1
        window.monitoring_history.table.selectRow(0)
        assert window.monitoring_history.table.selectionModel().selectedRows()
        window.monitoring_history.search.setText('no-matching-session')
        window.monitoring_history.refresh()
        assert window.monitoring_history.table.rows.rowCount() == 0
        window.monitoring_history.search.clear()
        window.monitoring_history.refresh()
        assert window.monitoring_history.table.rows.rowCount() == 1
        assert window.monitoring_history.table.styleSheet() == ''
        assert window.history.table.styleSheet() == ''
        style = window.styleSheet()
        for color in ('#101923', '#172638', '#1b2a3c', '#203348', '#dbe7f5',
                      '#a9bbcf', '#304258', '#2e537c', '#2563eb'):
            assert color in style
    finally:
        window.close()
