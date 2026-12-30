from config import default_config
from PySide6.QtWidgets import QLabel
from ui.dashboard import Dashboard, preview_columns


def test_preview_columns():
    assert [preview_columns(n) for n in range(7)] == [1, 1, 2, 3, 2, 3, 3]


def test_live_grid_tracks_active_cameras(qt, tmp_path):
    cfg = default_config()
    cfg['_phase2'] = True
    dashboard = Dashboard(cfg, lambda path: None, tmp_path)
    names = list(dashboard.cameras)[:3]
    try:
        assert dashboard.views.count() == 1
        assert dashboard.views.itemAt(0).widget() is dashboard.empty_cameras
        assert dashboard.empty_cameras.findChild(QLabel).text() == 'No active cameras'
        assert not hasattr(dashboard, 'camera_filter')
        assert dashboard.outside_filter.parent() is dashboard.metrics[0]

        dashboard.set_camera(names[0], 'Live')
        assert dashboard.views.count() == 1
        assert dashboard.views.itemAtPosition(0, 0).widget() is dashboard.cameras[names[0]]

        dashboard.set_camera(names[1], 'Live')
        assert dashboard.views.count() == 2
        assert dashboard.views.itemAtPosition(0, 1).widget() is dashboard.cameras[names[1]]

        dashboard.set_camera(names[2], 'Live')
        assert dashboard.views.count() == 3
        assert dashboard.views.itemAtPosition(0, 2).widget() is dashboard.cameras[names[2]]

        dashboard.set_camera(names[1], 'Offline')
        assert dashboard.views.count() == 2
        assert dashboard.views.itemAtPosition(0, 1).widget() is dashboard.cameras[names[2]]
        dashboard.set_camera(names[0], 'Disabled')
        dashboard.set_camera(names[2], 'Offline')
        assert dashboard.views.itemAt(0).widget() is dashboard.empty_cameras
    finally:
        dashboard.close()


def test_visit_details_replace_dwell_card(qt, tmp_path):
    cfg = default_config()
    cfg['_phase2'] = True
    dashboard = Dashboard(cfg, lambda path: None, tmp_path)
    try:
        assert [metric.text_layout.itemAt(0).widget().text() for metric in dashboard.metrics] == [
            'Live Outside', 'Live Inside', 'Entry', 'Exit']
        dashboard.update_state({'visit_details': [dict(visit_id='V1', person_id='P1',
                                                     entry='2026-12-29T10:00:00+00:00', exit=None,
                                                     dwell='00:04:03', state='Exit Pending',
                                                     entry_path=None, exit_path=None)]})
        assert dashboard.entry_snaps.rowCount() == 1
        assert dashboard.entry_snaps.item(0, 3).text() == 'Exit Pending'
        assert dashboard.entry_snaps.item(0, 4).text() == '00:04:03'
    finally:
        dashboard.close()
