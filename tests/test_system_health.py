import time

from config import default_config
from core.runtime import Runtime
from database.database_manager import Database
from services.system_health import collect
from ui.main_window import MainWindow


def wait_for(qt, condition, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        qt.processEvents()
        if condition():
            return
        time.sleep(.01)
    assert condition()


def test_health_before_monitoring_and_after_stop(qt, tmp_path):
    cfg = default_config()
    for camera in cfg['cameras'].values():
        camera['type'] = 'disabled'
    db = Database(tmp_path / 'data')
    window = MainWindow(tmp_path, cfg, db)
    runtime = Runtime(tmp_path, cfg, db, window)
    try:
        window.navigate(3)
        window.configuration.setCurrentWidget(window.enterprise.health)
        wait_for(qt, lambda: 'Database: Available' in window.enterprise.health.toPlainText())
        report = window.enterprise.health.toPlainText()
        assert 'Cpu Percent:' in report and 'Disk Free Gib:' in report
        assert 'Camera Status:' in report and 'Not Configured' in report
        assert 'Capture Fps:' in report and 'Inference Fps:' in report
        assert 'Model Status:' in report and 'Rfid Status:' in report
        assert 'Recording Status: Idle' in report and 'Worker Status:' in report
        assert 'Waiting' not in window.enterprise.health.updated.text()
        window.enterprise.health.refresh_button.click()
        wait_for(qt, lambda: runtime.enterprise.health_future is None)
        runtime.stop_monitoring()
        runtime.enterprise.next_health = 0
        wait_for(qt, lambda: runtime.enterprise.health_future is not None)
        wait_for(qt, lambda: runtime.enterprise.health_future is None)
        assert 'Database: Available' in window.enterprise.health.toPlainText()
    finally:
        runtime.stop()
        window.close()


def test_failed_metric_does_not_blank_health(tmp_path, monkeypatch, caplog):
    db = Database(tmp_path / 'data')
    def failed():
        raise RuntimeError('cpu probe failed')
    monkeypatch.setattr('services.system_health.psutil.cpu_percent', failed)
    values = collect(dict(started_at=time.monotonic(), camera_status={}, capture_fps={},
                          inference_fps={}, model_status={}, rfid_status={},
                          recording_status='Idle', worker_status={}), db)
    assert values['cpu_percent'] == 'Unavailable'
    assert values['database'] == 'Available'
    assert values['recording_status'] == 'Idle'
    assert 'cpu probe failed' in caplog.text
