from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout

from ui.widgets.settings import SettingsPage, caption, checkbox, form, panel


class SystemSettings(SettingsPage):
    def __init__(self, cfg, save):
        super().__init__(cfg, save, "System settings",
                         "Manage this device, workflow timing and local storage.")
        columns = QHBoxLayout()
        columns.setSpacing(14)
        self.content.addLayout(columns)
        left, right = QVBoxLayout(), QVBoxLayout()
        for column in (left, right):
            column.setSpacing(14)
            columns.addLayout(column, 1)
        device, body = panel("Device information")
        rows = form(body)
        for name, key in (("Branch", "branch"), ("Device ID", "device_id")):
            field = QLineEdit(cfg["system"][key])
            field.setMaxLength(80)
            field.setMinimumHeight(30)
            self.fields[key] = field
            rows.addRow(name, field)
        for name, key in (("Show detection overlays", "overlay"),
                          ("Show developer performance metrics", "developer_mode")):
            self.fields[key] = checkbox(name, cfg["system"][key])
            body.addWidget(self.fields[key])
        left.addWidget(device)
        storage, body = panel("Local storage")
        self.system_fields(form(body), [("Retention period", "retention_days", " days")])
        body.addWidget(caption("The app removes closed sessions, evidence and automatic reports "
                               "after this period. Exported copies are kept.", True))
        left.addWidget(storage)
        left.addStretch()
        workflow, body = panel("Automatic session timing")
        self.system_fields(form(body), [
            ("Entrance confirmation", "confirmation_seconds", " s"),
            ("Empty vault confirmation", "empty_seconds", " s"),
            ("No-entry timeout", "inactivity_seconds", " s"),
            ("Remaining person timeout", "remaining_seconds", " s"),
            ("Tracking loss tolerance", "track_loss_seconds", " s"),
        ])
        right.addWidget(workflow)
        crossing, body = panel("Doorway crossings")
        self.system_fields(form(body), [
            ("Crossing confirmation", "crossing_frames", " frames"),
            ("Line hysteresis", "hysteresis", ""),
            ("Minimum movement", "min_movement", ""),
        ])
        body.addWidget(caption("Movement and hysteresis use normalized image coordinates "
                               "from 0 to 1. Adjust them after drawing the crossing line.", True))
        right.addWidget(crossing)
        right.addStretch()
        self.content.addStretch()
