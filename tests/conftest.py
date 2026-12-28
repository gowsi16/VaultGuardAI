import os
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["YOLO_OFFLINE"] = "true"
os.environ["YOLO_AUTOINSTALL"] = "false"


@pytest.fixture(scope="session", autouse=True)
def qt(tmp_path_factory):
    # Keep test caches separate from the protected live data directory.
    os.environ["YOLO_CONFIG_DIR"] = str(tmp_path_factory.mktemp("model-config"))
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFontDatabase, QFont
    app = QApplication.instance() or QApplication([])
    if os.name == "nt" and not QFontDatabase.families():
        for name in ("segoeui", "seguisb", "segoeuib"):
            QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{name}.ttf")
        app.setFont(QFont("Segoe UI", 10))
    yield app
