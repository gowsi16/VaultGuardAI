"""Decode evidence thumbnails only when the operator chooses to show them."""
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLayout, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

from ui.icons import icon
from ui.widgets.activity import STATUS, heading


class PersonCard(QFrame):
    def __init__(self, person, panel):
        super().__init__()
        self.setObjectName("personCard")
        self.setStyleSheet("QFrame#personCard { background:#172638; border:1px solid #304258; border-radius:8px; }")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 7, 10, 7)
        layout.setSpacing(9)
        for key, name, symbol in (("person", person["id"], "users"), ("card", "ID card", "card"),
                                  ("face", "Face", "face")):
            relative = person[key + "_path"]
            button = QToolButton()
            button.setStyleSheet("background:#203348; padding:0; border-radius:6px; border:1px solid #304258;")
            button.setFixedSize(44, 40)
            button.setIconSize(QSize(19, 19))
            button.setIcon(icon(symbol, "#8194ad", 19))
            button.setEnabled(False)
            if relative and panel.toggle.isChecked():
                path = (panel.directory / relative).resolve()
                if panel.directory in path.parents and path.is_file():
                    reader = QImageReader(str(path))
                    if reader.size().isValid():
                        reader.setScaledSize(reader.size().scaled(80, 72, Qt.KeepAspectRatio))
                    image = reader.read()
                    if not image.isNull():
                        if panel.audit:
                            panel.audit("View thumbnail", relative)
                        button.setIconSize(QSize(40, 36))
                        button.setIcon(QIcon(QPixmap.fromImage(image)))
                        button.setEnabled(True)
                        button.setToolTip("Enlarge " + name)
                        button.clicked.connect(lambda _, value=relative: panel.open_evidence(value))
                        button.setCursor(Qt.PointingHandCursor)
            layout.addWidget(button)
            labels = QVBoxLayout()
            labels.setSpacing(1)
            title = QLabel(name)
            title.setStyleSheet("font-weight:650; font-size:12px;")
            labels.addWidget(title)
            if key != "person":
                status = QLabel("Completed" if relative else "Pending")
                color = "#087e59" if relative else "#6b7d94"
                status.setStyleSheet(f"color:{color}; font-size:11px;")
                labels.addWidget(status)
            layout.addLayout(labels, 1)
        overall = QLabel(person["status"])
        fg, bg = STATUS.get(person["status"], STATUS["PENDING"])
        overall.setStyleSheet(f"font-weight:650; color:{fg}; background:{bg}; "
                              "font-size:10px; padding:4px 7px; border-radius:6px;")
        layout.addWidget(overall)


class CapturePanel(QFrame):
    def __init__(self, open_evidence, directory, audit=None):
        super().__init__()
        self.setObjectName("card")
        self.open_evidence = open_evidence
        self.directory = Path(directory).resolve()
        self.audit = audit
        self.records = []
        self.rows = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 12, 10)
        header = heading("Person captures", "card")
        self.progress = QLabel("0 of 0 complete")
        self.progress.setStyleSheet("color:#62758f; font-size:12px;")
        header.insertWidget(2, self.progress)
        self.toggle = QPushButton("Show images")
        self.toggle.setIcon(icon("eye", "#2867ca", 14))
        self.toggle.setCheckable(True)
        self.toggle.setStyleSheet("font-size:12px; padding:3px 8px; color:#2867ca;")
        self.toggle.setEnabled(False)
        self.toggle.toggled.connect(self._toggle_images)
        header.addWidget(self.toggle)
        layout.addLayout(header)
        self.empty = QLabel("No capture records yet")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet("color:#70839a;")
        layout.addWidget(self.empty, 1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(48)
        content = QWidget()
        content.setStyleSheet("background:transparent;")
        self.cards = QVBoxLayout(content)
        self.cards.setSizeConstraint(QLayout.SetMinAndMaxSize)
        self.cards.setContentsMargins(0, 0, 4, 0)
        self.cards.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(content)
        layout.addWidget(self.scroll, 1)
        self.scroll.hide()

    def _toggle_images(self, visible):
        self.toggle.setText("Hide images" if visible else "Show images")
        self.populate(self.records)

    def hide_images(self):
        self.toggle.setChecked(False)

    def populate(self, people):
        self.records = [dict(p) for p in people]
        self.scroll.setVisible(bool(people))
        self.empty.setVisible(not people)
        self.toggle.setEnabled(bool(people))
        complete = sum(bool(p["face_path"] and p["card_path"]) for p in people)
        self.progress.setText(f"{complete} of {len(people)} complete")
        current = {p["id"] for p in people}
        for pid in self.rows.keys() - current:
            old = self.rows.pop(pid)[1]
            self.cards.removeWidget(old)
            old.hide()
            old.deleteLater()
        for idx, person in enumerate(people):
            pid = person["id"]
            signature = (person["status"], person["person_path"], person["face_path"],
                         person["card_path"], self.toggle.isChecked())
            if pid in self.rows:
                previous, old = self.rows[pid]
                if previous == signature:
                    continue
                self.cards.removeWidget(old)
                old.hide()
                old.deleteLater()
            widget = PersonCard(person, self)
            self.cards.insertWidget(idx, widget)
            self.rows[pid] = (signature, widget)
