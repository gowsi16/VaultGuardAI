from config import default_config
from database.database_manager import Database
from ui.main_window import MainWindow, NAV
from database.enterprise import EnterpriseStore


def test_four_menus_and_all_report_configuration_tabs(qt, tmp_path):
    cfg = default_config()
    db = Database(tmp_path / 'data')
    window = MainWindow(tmp_path, cfg, db)
    try:
        assert [name for _, name in NAV] == ['Live Monitoring', 'Evidence', 'Reports', 'Configuration']
        assert window.stack.count() == len(window.buttons) == 4
        assert [window.reports_tabs.tabText(i) for i in range(window.reports_tabs.count())] == [
            'Session History', 'Alerts & Violations', 'Event History', 'Daily Reports',
            'Weekly Reports', 'Monthly Reports', 'PDF Export']
        assert [window.configuration.tabText(i) for i in range(window.configuration.count())] == [
            'General Settings', 'Camera Setup', 'Zone & ROI Setup', 'RFID Setup',
            'SOP Rules', 'Recording & Storage', 'System Health']
        for page in (window.reports_tabs, window.configuration, window.evidence_browser):
            for index in range(page.count()):
                page.setCurrentIndex(index)
                qt.processEvents()
                assert page.currentIndex() == index
        window.open_alerts()
        assert window.stack.currentWidget() is window.reports_tabs
        assert window.reports_tabs.currentWidget() is window.alerts_tabs
        assert window.alerts_tabs.currentWidget() is window.violations_history
        assert window.mode_selector.currentText() == 'Unified Monitoring'
    finally:
        window.close()


def test_moved_history_and_evidence_read_existing_records(qt, tmp_path):
    db = Database(tmp_path / 'data')
    with db.connect() as conn:
        conn.execute("INSERT INTO violations(id,time,zone_id,camera_id,severity,expected,actual,status,remarks) VALUES (?,?,?,?,?,?,?,?,?)",
                     ('v1', '2026-01-02T09:00:00', 'vault-room', 'vault', 'High', 'badge', 'absent', 'OPEN', 'Missing evidence'))
        conn.execute("INSERT INTO tracking_events VALUES (?,?,?,?,?,?,?)",
                     ('e1', None, 'entrance', '7', '2026-01-02T09:01:00', 'arrival', '{}'))
        conn.execute("INSERT INTO evidence_records VALUES (?,?,?,?,?,?,1)",
                     ('a1', None, None, '2026-01-02T09:02:00', 'face', 'sessions/a1/face.jpg'))
    window = MainWindow(tmp_path, default_config(), db)
    try:
        window.violations_history.refresh()
        window.event_history.refresh()
        window.evidence_browser.refresh_category('Face Snapshots')
        assert window.violations_history.grid.rowCount() == 1
        assert window.event_history.grid.rowCount() == 1
        assert window.evidence_browser.tables['Face Snapshots'].rowCount() == 1
        window.violations_history.search.setText('missing evidence')
        assert window.violations_history.grid.rowCount() == 1
        window.violations_history.search.setText('not present')
        assert window.violations_history.grid.rowCount() == 0
    finally:
        window.close()


def test_rule_seed_is_idempotent_and_has_sixteen_primary_definitions(tmp_path):
    db = Database(tmp_path / 'data')
    store = EnterpriseStore(db)
    cfg = default_config()
    store.seed(cfg)
    first = store.configs('rules')
    store.seed(cfg)
    second = store.configs('rules')
    primary = [r for r in second if r.get('primary')]
    assert len({r['name'] for r in primary}) == 16
    assert len(first) == len(second)
    with db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM rule_evaluations').fetchone()[0] == 0
