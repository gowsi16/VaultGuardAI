from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)

from config import SYSTEM_LIMITS, validate_config


def caption(text, wrap=False):
    label = QLabel(text)
    label.setObjectName("subtitle")
    label.setWordWrap(wrap)
    label.setTextFormat(Qt.PlainText)
    return label


def heading(text):
    title = QLabel(text)
    title.setStyleSheet("font-size:16px; font-weight:600; color:#142d51")
    return title


def panel(title=None):
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(18, 14, 18, 14)
    layout.setSpacing(12)
    if title:
        layout.addWidget(heading(title))
    return card, layout


def form(layout):
    rows = QFormLayout()
    rows.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    rows.setLabelAlignment(Qt.AlignVCenter | Qt.AlignLeft)
    rows.setVerticalSpacing(9)
    rows.setHorizontalSpacing(14)
    layout.addLayout(rows)
    return rows


def numeric(value, limits, suffix=""):
    if type(limits[0]) is int:
        field = QSpinBox()
    else:
        field = QDoubleSpinBox()
        field.setDecimals(3 if limits[1] <= 1 else 2)
        field.setSingleStep(0.01 if limits[1] <= 1 else 0.1)
    field.setRange(*limits)
    field.setValue(value)
    field.setSuffix(suffix)
    field.setMinimumHeight(30)
    return field


def choices(items, current):
    field = QComboBox()
    for label, data in items:
        field.addItem(label, data)
        if data == current:
            field.setCurrentIndex(field.count() - 1)
    field.setMinimumHeight(30)
    return field


def checkbox(text, checked):
    field = QCheckBox(text)
    field.setChecked(checked)
    return field


def values(fields):
    result = {}
    for key, field in fields.items():
        if isinstance(field, QLineEdit):
            result[key] = field.text().strip()
        elif isinstance(field, QCheckBox):
            result[key] = field.isChecked()
        elif isinstance(field, QComboBox):
            result[key] = field.currentData()
        else:
            result[key] = field.value()
    return result


class SettingsPage(QWidget):
    def __init__(self, cfg, save, title, description):
        super().__init__()
        self.cfg = cfg
        self.save = save
        self.fields = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        header = QHBoxLayout()
        text = QVBoxLayout()
        text.setSpacing(3)
        label = QLabel(title)
        label.setObjectName("title")
        text.addWidget(label)
        text.addWidget(caption(description))
        header.addLayout(text, 1)
        self.apply = QPushButton("Save changes")
        self.apply.setObjectName("primary")
        self.apply.setMinimumSize(134, 36)
        self.apply.clicked.connect(self.submit)
        header.addWidget(self.apply)
        layout.addLayout(header)
        self.error = QLabel()
        self.error.setStyleSheet("color:#bc2941; background:#fff0f0; padding:10px; border-radius:6px")
        self.error.setWordWrap(True)
        self.error.setTextFormat(Qt.PlainText)
        self.error.hide()
        layout.addWidget(self.error)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("QScrollArea, QWidget#settingsContent { background:transparent; }")
        body = QWidget()
        body.setObjectName("settingsContent")
        self.content = QVBoxLayout(body)
        self.content.setContentsMargins(0, 0, 5, 1)
        self.content.setSpacing(14)
        self.scroll.setWidget(body)
        layout.addWidget(self.scroll, 1)

    def system_fields(self, rows, items):
        for name, key, suffix in items:
            self.fields[key] = numeric(self.cfg["system"][key], SYSTEM_LIMITS[key], suffix)
            rows.addRow(name, self.fields[key])

    def collect(self, result):
        result["system"].update(values(self.fields))

    def submit(self):
        self.error.hide()
        result = deepcopy(self.cfg)
        try:
            self.collect(result)
            validate_config(result)
        except ValueError as error:
            self.error.setText(str(error))
            self.error.show()
            return
        self.save(result)
