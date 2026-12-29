"""Run the real Qt event loop twice, using a disposable installation directory."""
import os
from pathlib import Path
import subprocess
import sys
import textwrap


def test_start_restart_and_exit_without_models_or_hardware(tmp_path):
    script = """
    from pathlib import Path
    import sys
    import main
    from config import default_config, save_config
    from PySide6.QtCore import QTimer

    main.ROOT = Path(sys.argv[1])
    cfg = default_config()
    cfg["system"]["developer_mode"] = True
    for camera in cfg["cameras"].values():
        camera.update(type="file", file=str(main.ROOT / "missing.avi"))
    save_config(main.ROOT, cfg)
    def unexpected(*args):
        print("Unexpected startup dialog", args[-1], flush=True)
        raise RuntimeError("Unexpected startup dialog")
    main.QMessageBox.critical = main.QMessageBox.warning = unexpected
    seen = []
    class CheckedWindow(main.MainWindow):
        def showMaximized(self):
            super().showMaximized()
            assert self.start_button.isEnabled()
            QTimer.singleShot(0,self.start_button.click)
            QTimer.singleShot(1500, self.inspect_window)
        def inspect_window(self):
            seen.append((
                self.live.workflow.text(), self.live.instruction.text(),
                self.model_states.get("person"), self.camera_states.get("vault"),
                "RAM" in self.metrics.text(),
            ))
            if len(seen) == 1:
                self.restart_requested.emit()
            else:
                self.close()

    main.MainWindow = CheckedWindow
    assert main.main() == 0
    assert seen == [("PHASE 2", "Monitoring active", "Missing", "Offline", True)] * 2, seen
    assert not (main.ROOT / "storage" / "monitor.lock").exists()
    """
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    run = subprocess.run([sys.executable, "-c", textwrap.dedent(script), str(tmp_path)],
                         env=env, cwd=Path(__file__).resolve().parents[1], timeout=45,
                         capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
