"""VaultGuardAI desktop monitoring application. Python 3.11 / PySide6."""
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent

# A direct invocation from a standard Windows terminal can use the installed
# project environment without a PowerShell activation script.
if __name__ == "__main__" and sys.prefix == sys.base_prefix:
    interpreter = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if interpreter.is_file() and (ROOT / ".venv" / "pyvenv.cfg").is_file():
        import subprocess
        sys.exit(subprocess.call([str(interpreter), str(ROOT / "main.py"), *sys.argv[1:]]))

os.environ.setdefault("OMP_NUM_THREADS", str(max(1, min(4, (os.cpu_count() or 2) - 1))))
os.environ.setdefault("MKL_NUM_THREADS", os.environ["OMP_NUM_THREADS"])
os.environ.update(YOLO_OFFLINE="true", YOLO_AUTOINSTALL="false", YOLO_VERBOSE="false",
                  YOLO_CONFIG_DIR=str(ROOT / "storage"),
                  OPENCV_LOG_LEVEL="SILENT", OPENCV_FFMPEG_LOGLEVEL="-8")

import cv2  # noqa: E402

# Some Linux OpenCV wheels set search paths to their bundled Qt5 libraries.
for key in ("QT_QPA_PLATFORM_PLUGIN_PATH", "QT_QPA_FONTDIR"):
    if "cv2" in os.environ.get(key, ""):
        os.environ.pop(key)

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox

from config import load_config
from database.database_manager import Database
from services.local_storage import protect
from ui.main_window import MainWindow
from core.runtime import Runtime


def data_path(root, cfg):
    test = cfg["system"]["video_mode"] or any(c["type"] == "file" for c in cfg["cameras"].values())
    return root / "storage" / "video-tests" if test else root / "storage"


def main():
    os.chdir(ROOT)
    if os.name == "posix":
        os.umask(0o077)
    app = QApplication(sys.argv)
    app.setApplicationName("VaultGuardAI")
    app.setOrganizationName("VaultGuardAI")
    app.setStyle("Fusion")
    cv2.setNumThreads(1)
    try:
        protect(ROOT / "storage")
        protect(ROOT / "logs")
        lock = QLockFile(str(ROOT / "storage" / "monitor.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(100):
            QMessageBox.warning(None, "Monitoring", "This installation is already running or locked.")
            return 1
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                            handlers=[RotatingFileHandler(ROOT / "logs" / "vault.log", maxBytes=1_000_000,
                                                          backupCount=4, encoding="utf-8")])
        while True:
            cfg = load_config(ROOT)
            db = Database(data_path(ROOT, cfg))
            from database.enterprise import EnterpriseStore
            if not (ROOT / "storage" / "settings.yaml").exists() and not EnterpriseStore(db).configs('zones') and 'branch' not in cfg['cameras']:
                from copy import deepcopy
                from config import default_config, save_config
                cfg['cameras']['branch'] = deepcopy(default_config()['cameras']['entrance'])
                cfg['cameras']['branch'].update(type='disabled', index=2, name='Branch Entrance')
                cfg['roi']['branch'] = deepcopy(default_config()['roi']['vault'])
                save_config(ROOT, cfg)
            db.save_settings(cfg)
            from services.phase2 import activate_phase2
            activate_phase2(cfg, db)
            window = MainWindow(ROOT, cfg, db)
            runtime = Runtime(ROOT, cfg, db, window)
            window.restart_requested.connect(lambda: app.exit(42))
            window.showMaximized()
            window.start_button.clicked.connect(runtime.start)
            window.stop_button.clicked.connect(runtime.stop_monitoring)
            try:
                result = app.exec()
            finally:
                window.timer.stop()
                runtime.stop()
                window.hide()
                window.deleteLater()
                logging.info("Monitoring stopped")
            if result != 42:
                return result
    except Exception as exc:
        logging.error("Startup or shutdown failure (%s)", type(exc).__name__)
        message = str(exc) if isinstance(exc, ValueError) else (
            "Unable to initialize local services. Check storage permissions, database version and disk space.")
        QMessageBox.critical(None, "Monitoring unavailable", message)
        return 1


if __name__ == "__main__":
    sys.exit(main())
