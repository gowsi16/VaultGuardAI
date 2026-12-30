"""Local session journal and audited evidence links."""
from datetime import datetime
from core.occupancy_manager import occupied, seconds

from PySide6.QtCore import QAbstractTableModel, QDate, QModelIndex, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDateEdit, QDialog, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QStyle, QStyledItemDelegate,
    QTableView, QTabWidget, QVBoxLayout, QWidget,
)


def timestamp(value, short=False):
    if not value:
        return "—"
    dt = datetime.fromisoformat(value).astimezone()
    return dt.strftime("%H:%M:%S" if short else "%d %b %Y  %H:%M:%S")


def duration(seconds):
    hours, rest = divmod(max(0, int(seconds)), 3600)
    return f"{hours:02d}:{rest // 60:02d}:{rest % 60:02d}"


STATUS_COLORS = {
    "#52d4ad": ("DONE", "COMPLIANT", "COMPLETED"),
    "#8fbaff": ("ACTIVE", "IN PROGRESS"),
    "#ff8791": ("NON-COMPLIANT", "FAILED", "ALERT"),
    "#f7c878": ("SKIPPED",),
    "#c7a2ff": ("REVIEW REQUIRED", "INTERRUPTED"),
}


class StatusDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        value = index.data()
        color = next((c for c, statuses in STATUS_COLORS.items() if value in statuses), "#a9bbcf")
        painter.save()
        painter.setClipRect(option.rect)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor("#2e537c"))
        painter.setPen(QColor("#304258"))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(option.font)
        font.setWeight(QFont.Weight.DemiBold)
        font.setPixelSize(11)
        painter.setFont(font)
        width = min(QFontMetrics(font).horizontalAdvance(value) + 18, option.rect.width() - 4)
        box = QRect(option.rect.left() + 2, option.rect.center().y() - 11, width, 23)
        bg = QColor(color)
        bg.setAlpha(23)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(box, 7, 7)
        painter.setPen(QColor(color))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, value)
        painter.restore()


class Rows(QAbstractTableModel):
    """Format only visible cells, including in long session histories."""

    def __init__(self, columns, parent):
        super().__init__(parent)
        self.columns = columns
        self.items = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.columns[section][0]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.items[index.row()]
        _, key, _, style = self.columns[index.column()]
        value = row.get(key)
        if style == "link" and value:
            if role == Qt.ItemDataRole.ForegroundRole:
                return QColor("#2563eb")
            if role == Qt.ItemDataRole.ToolTipRole:
                return "Open evidence image"
            if role == Qt.ItemDataRole.DisplayRole:
                when = row.get(key.removesuffix("_path") + "_time") or row.get("time")
                return "View  " + timestamp(when, True) if when else "View image"
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            if style == "time":
                return timestamp(value)
            if style == "duration":
                return duration(value) if value is not None else "—"
            if style == "stay":
                if value is not None and row.get("reliable"):
                    return duration(value)
                return "Uncertain" if row["direction"] == "EXIT" else "—"
            return "—" if value is None or value == "" else str(value)

    def replace(self, rows):
        self.beginResetModel()
        self.items = rows
        self.endResetModel()


class RecordsTable(QTableView):
    def __init__(self, columns, empty, open_evidence=None):
        super().__init__()
        self.rows = Rows(columns, self)
        self.setModel(self.rows)
        self.empty = empty
        self.open_evidence = open_evidence
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(42)
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setMinimumSectionSize(65)
        for index, (_, _, width, style) in enumerate(columns):
            if width:
                self.setColumnWidth(index, width)
            else:
                header.setSectionResizeMode(index, QHeaderView.ResizeMode.Stretch)
            if style == "status":
                self.setItemDelegateForColumn(index, StatusDelegate(self))
        if open_evidence:
            self.setMouseTracking(True)
            self.entered.connect(self._hover)
            self.viewportEntered.connect(self.viewport().unsetCursor)
            self.clicked.connect(self._open)

    def _link(self, index):
        if index.isValid():
            _, key, _, style = self.rows.columns[index.column()]
            if style == "link":
                return self.rows.items[index.row()].get(key)
        return None

    def _hover(self, index):
        if self._link(index):
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().unsetCursor()

    def _open(self, index):
        path = self._link(index)
        if path:
            self.open_evidence(path)

    def keyPressEvent(self, event):
        if self.open_evidence and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._open(self.currentIndex())
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.rows.items:
            with QPainter(self.viewport()) as painter:
                painter.setPen(QColor("#687992"))
                painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, self.empty)

    def current_record(self):
        index = self.currentIndex()
        return self.rows.items[index.row()] if index.isValid() else None

    def display(self, rows):
        selected = self.current_record()
        self.rows.replace(rows)
        if rows:
            row = next((i for i, item in enumerate(rows) if selected and item["id"] == selected["id"]), 0)
            self.selectRow(row)


def card(layout):
    frame = QFrame(objectName="card")
    layout.addWidget(frame, 1)
    body = QVBoxLayout(frame)
    body.setContentsMargins(18, 15, 18, 15)
    body.setSpacing(14)
    return body


def label_text(value, style="subtitle"):
    label = QLabel(objectName=style)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(value)
    return label


def filters(*options):
    box = QComboBox()
    box.addItems(options)
    return box


class DateFilter(QDateEdit):
    def __init__(self, title):
        super().__init__()
        self.setCalendarPopup(True)
        self.setDisplayFormat("dd MMM yyyy")
        self.setSpecialValueText(title)
        self.setAccessibleName(title)
        self.reset()

    def reset(self):
        self.setDate(self.minimumDate())
        today = QDate.currentDate()
        self.calendarWidget().setCurrentPage(today.year(), today.month())

    def value(self):
        return "" if self.date() == self.minimumDate() else self.date().toString(Qt.DateFormat.ISODate)


class SessionDetails(QDialog):
    def __init__(self, session, open_evidence, parent):
        super().__init__(parent)
        self.setWindowTitle("Session details")
        self.resize(1000, 590)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        s = session
        layout.addWidget(label_text(s["id"], "title"))
        metadata = label_text(f"{s['branch']}   /   {s['device_id']}      •      "
                              f"{timestamp(s['start'])}   –   {timestamp(s['end'])}")
        metadata.setWordWrap(True)
        layout.addWidget(metadata)
        as_of = datetime.fromisoformat(s["end"] or s.get("observed_at", s["start"]))
        vault_time = occupied(s, as_of) if s.get("occupied_since") else s["occupied"]
        layout.addWidget(label_text(f"{s['status']}      •      {s['compliance']}      •      "
                                    f"{s['entries']} entered       {s['exits']} exited       "
                                    f"{duration(vault_time)} occupied      "
                                    f"{duration(seconds(s['start'], as_of))} total", "summary"))
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        for title, key, columns in (
            ("Activity", "events", [
                ("Time", "time", 176, "time"), ("Activity", "name", 0, ""),
                ("Person", "person", 72, ""), ("Status", "status", 152, "status"),
                ("Notes", "remarks", 0, ""), ("Evidence", "evidence", 105, "link"),
            ]),
            ("Captures", "persons", [
                ("Reference", "id", 105, ""), ("Arrival", "arrived", 176, "time"),
                ("Person", "person_path", 0, "link"), ("ID card", "card_path", 0, "link"),
                ("Face", "face_path", 0, "link"), ("Status", "status", 152, "status"),
            ]),
            ("Crossings", "crossings", [
                ("Time", "time", 176, "time"), ("Direction", "direction", 0, ""),
                ("Vault track", "track", 0, ""), ("Inside", "occupancy", 0, ""),
                ("Stay", "stay", 0, "stay"), ("Evidence", "evidence", 0, "link"),
            ]),
            ("Alerts", "alerts", [
                ("Time", "time", 176, "time"), ("Alert", "name", 0, ""),
                ("Status", "status", 152, "status"), ("Notes", "remarks", 0, ""),
            ]),
        ):
            table = RecordsTable(columns, "No records in this section.", open_evidence)
            table.display(s[key])
            tabs.addTab(table, f"{title}  ({len(s[key])})")
        footer = QHBoxLayout()
        footer.addWidget(label_text("Entrance references and vault tracks are independent."))
        footer.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        layout.addLayout(footer)


class HistoryPage(QWidget):
    def __init__(self, db, open_evidence, export_pdf, export_csv):
        super().__init__()
        self.db = db
        self.open_evidence = open_evidence
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        header = QHBoxLayout()
        header.addWidget(label_text("Session history", "title"))
        header.addStretch()
        self.csv = QPushButton("Export CSV")
        self.pdf = QPushButton("Export PDF")
        self.details = QPushButton("View details", objectName="primary")
        for button in (self.csv, self.pdf, self.details):
            header.addWidget(button)
        layout.addLayout(header)
        body = card(layout)
        bar = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search session ID")
        self.search.setClearButtonEnabled(True)
        self.start = DateFilter("Start date")
        self.end = DateFilter("End date")
        self.compliance = filters("All results", "COMPLIANT", "NON-COMPLIANT", "REVIEW REQUIRED",
                                  "NOT APPLICABLE", "IN PROGRESS")
        self.status = filters("All statuses", "ACTIVE", "COMPLETED", "NO ENTRY", "INTERRUPTED")
        self.alerts = filters("All alerts", "With alerts", "Without alerts")
        reset = QPushButton("Reset")
        bar.addWidget(self.search, 1)
        bar.addWidget(label_text("From"))
        bar.addWidget(self.start)
        bar.addWidget(label_text("Through"))
        bar.addWidget(self.end)
        body.addLayout(bar)
        selection = QHBoxLayout()
        for widget in (self.compliance, self.status, self.alerts):
            selection.addWidget(widget)
        selection.addStretch()
        selection.addWidget(reset)
        body.addLayout(selection)
        self.table = RecordsTable([
            ("Session ID", "id", 0, ""), ("Started", "start", 178, "time"),
            ("Status", "status", 118, "status"), ("SOP result", "compliance", 152, "status"),
            ("Persons", "count", 74, ""), ("Cards", "cards", 66, ""), ("Faces", "faces", 66, ""),
            ("Entries", "entries", 72, ""), ("Exits", "exits", 65, ""), ("Alerts", "alert_count", 66, ""),
        ], "No sessions match the current filters.")
        body.addWidget(self.table, 1)
        footer = QHBoxLayout()
        self.total = label_text("")
        footer.addWidget(self.total)
        footer.addStretch()
        refresh = QPushButton("Refresh")
        footer.addWidget(refresh)
        body.addLayout(footer)
        self.delay = QTimer(self, singleShot=True, interval=200)
        self.delay.timeout.connect(self.refresh)
        for signal in (self.search.textChanged, self.start.dateChanged, self.end.dateChanged,
                       self.compliance.currentIndexChanged, self.status.currentIndexChanged, self.alerts.currentIndexChanged):
            signal.connect(self._defer)
        self.search.returnPressed.connect(self.refresh)
        self.table.doubleClicked.connect(self.show_details)
        self.details.clicked.connect(self.show_details)
        self.csv.clicked.connect(lambda: export_csv(self.table.rows.items))
        self.pdf.clicked.connect(lambda: export_pdf(self.table.current_record()["id"]))
        reset.clicked.connect(self.reset)
        refresh.clicked.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def _defer(self):
        # Prevent exporting stale rows while waiting for the current search to finish.
        for button in (self.csv, self.pdf, self.details):
            button.setEnabled(False)
        self.delay.start()

    def reset(self):
        self.search.clear()
        self.start.reset()
        self.end.reset()
        for box in (self.compliance, self.status, self.alerts):
            box.setCurrentIndex(0)
        self.refresh()

    def refresh(self):
        self.delay.stop()
        values = [b.currentText() if b.currentIndex() else "" for b in (self.compliance, self.status, self.alerts)]
        start, end = self.start.value(), self.end.value()
        if end and start > end:
            rows = []
            self.total.setText("The end date must be on or after the start date.")
        else:
            rows = self.db.history(self.search.text().strip(), start, end, *values)
            self.total.setText(f"{len(rows):,} session" + ("" if len(rows) == 1 else "s"))
        self.table.display(rows)
        for button in (self.csv, self.pdf, self.details):
            button.setEnabled(bool(rows))

    def show_details(self):
        record = self.table.current_record()
        if not record:
            return
        session = self.db.get(record["id"])
        if session is None:
            self.refresh()
            QMessageBox.information(self, "Session details", "This session is no longer available.")
            return
        dialog = SessionDetails(session, self.open_evidence, self)
        dialog.exec()
        dialog.deleteLater()


class MonitoringSessionDetails(QDialog):
    def __init__(self, details, open_evidence, export_pdf, parent):
        super().__init__(parent)
        self.setWindowTitle("Monitoring session details")
        self.resize(1040, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        s = details["session"]
        layout.addWidget(label_text(s["id"], "title"))
        dur_text = duration(s["duration"]) if s.get("duration") is not None else "Active"
        report_path = s.get("report")
        from pathlib import Path
        has_report = bool(report_path and Path(report_path).is_file())
        meta = (
            f"Start: {timestamp(s.get('start'))}   •   End: {timestamp(s.get('end'))}   •   "
            f"Duration: {dur_text}   •   Mode: {s.get('mode', 'Legacy Monitoring')}   •   Status: {s.get('status')}"
        )
        summary = (
            f"Entries: {s.get('entries', 0)}   •   Exits: {s.get('exits', 0)}   •   "
            f"Peak occupancy: {s.get('peak_occupancy', 0)}   •   "
            f"Violations: {s.get('violations', 0)}   •   "
            f"Report: {'Available' if has_report else 'Not generated'}"
        )
        layout.addWidget(label_text(meta))
        layout.addWidget(label_text(summary, "summary"))
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        sections = (
            ("Timeline", details["events"], [
                ("Time", "time", 172, "time"), ("Camera", "camera_id", 100, ""),
                ("Journey", "journey_id", 150, ""), ("Event", "event", 160, ""),
                ("Details", "payload", 0, ""),
            ]),
            ("Snapshots", details["snapshots"], [
                ("Time", "time", 172, "time"), ("Kind", "kind", 100, ""),
                ("Journey", "journey_id", 150, ""), ("Visit", "visit_id", 150, ""),
                ("Snapshot", "path", 0, "link"),
            ]),
            ("Visits", details["visits"], [
                ("Visit ID", "id", 150, ""), ("Journey", "journey_id", 145, ""),
                ("Zone", "zone_id", 100, ""), ("Entry", "entry", 164, "time"),
                ("Exit", "exit", 164, "time"), ("Dwell Time", "dwell", 100, "duration"),
                ("Status", "status", 118, "status"), ("Compliance", "compliance", 136, "status"),
            ]),
            ("Violations", details["violations"], [
                ("Time", "time", 172, "time"), ("Rule", "rule_id", 140, ""),
                ("Camera", "camera_id", 100, ""), ("Expected", "expected", 170, ""),
                ("Actual", "actual", 170, ""), ("Status", "status", 118, "status"),
            ]),
            ("RFID Reads", details.get("reads", []), [
                ("Time", "time", 172, "time"), ("Reader", "reader_id", 130, ""),
                ("TID / EPC", "uid", 180, ""), ("Status", "status", 150, ""),
                ("Details", "payload", 0, ""),
            ]),
        )
        for title, rows, columns in sections:
            table = RecordsTable(columns, "No records recorded in this monitoring session.", open_evidence)
            table.display(rows)
            tabs.addTab(table, f"{title}  ({len(rows)})")
        footer = QHBoxLayout()
        if has_report:
            open_btn = QPushButton("Open PDF Report")
            def _open_pdf():
                from PySide6.QtCore import QUrl
                from PySide6.QtGui import QDesktopServices
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(report_path).resolve())))
            open_btn.clicked.connect(_open_pdf)
            footer.addWidget(open_btn)
        pdf_btn = QPushButton("Export PDF Report")
        pdf_btn.clicked.connect(lambda: export_pdf(s["id"]))
        footer.addWidget(pdf_btn)
        footer.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        layout.addLayout(footer)


class MonitoringHistoryPage(QWidget):
    def __init__(self, db, open_evidence, export_pdf):
        super().__init__()
        self.db = db
        self.open_evidence = open_evidence
        self.export_pdf = export_pdf
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        header = QHBoxLayout()
        header.addWidget(label_text("Session history", "title"))
        header.addStretch()
        self.pdf = QPushButton("Export PDF")
        self.open_pdf_btn = QPushButton("Open Report")
        self.details = QPushButton("View details", objectName="primary")
        for button in (self.open_pdf_btn, self.pdf, self.details):
            header.addWidget(button)
        layout.addLayout(header)
        body = card(layout)
        bar = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search session ID")
        self.search.setClearButtonEnabled(True)
        self.start = DateFilter("Start date")
        self.end = DateFilter("End date")
        self.status = filters("All statuses", "ACTIVE", "COMPLETED", "INTERRUPTED")
        self.mode = filters("All modes", "Unified Monitoring", "Camera Monitoring", "RFID Monitoring", "Legacy Monitoring")
        reset = QPushButton("Reset")
        bar.addWidget(self.search, 1)
        bar.addWidget(label_text("From"))
        bar.addWidget(self.start)
        bar.addWidget(label_text("Through"))
        bar.addWidget(self.end)
        bar.addWidget(self.status)
        bar.addWidget(self.mode)
        bar.addWidget(reset)
        body.addLayout(bar)
        self.table = RecordsTable([
            ("Session ID", "id", 155, ""),
            ("Monitoring mode", "mode", 150, ""),
            ("Start date", "start_date", 96, ""),
            ("Start time", "start_time", 84, ""),
            ("End date", "end_date", 96, ""),
            ("End time", "end_time", 84, ""),
            ("Duration", "duration_seconds", 84, "duration"),
            ("Entry count", "entries", 88, ""),
            ("Exit count", "exits", 82, ""),
            ("Peak vault occupancy", "peak_occupancy", 136, ""),
            ("Session status", "status", 118, "status"),
            ("Violation count", "violations", 104, ""),
            ("Report availability", "report_available", 122, ""),
        ], "No monitoring sessions match the current filters.")
        body.addWidget(self.table, 1)
        footer = QHBoxLayout()
        self.total = label_text("")
        footer.addWidget(self.total)
        footer.addStretch()
        refresh = QPushButton("Refresh")
        footer.addWidget(refresh)
        body.addLayout(footer)
        self.delay = QTimer(self, singleShot=True, interval=200)
        self.delay.timeout.connect(self.refresh)
        for signal in (self.search.textChanged, self.start.dateChanged, self.end.dateChanged,
                       self.status.currentIndexChanged, self.mode.currentIndexChanged):
            signal.connect(self._defer)
        self.search.returnPressed.connect(self.refresh)
        self.table.doubleClicked.connect(self.show_details)
        self.details.clicked.connect(self.show_details)
        self.pdf.clicked.connect(lambda: self._export_selected())
        self.open_pdf_btn.clicked.connect(lambda: self._open_selected_report())
        reset.clicked.connect(self.reset)
        refresh.clicked.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def _defer(self):
        for button in (self.open_pdf_btn, self.pdf, self.details):
            button.setEnabled(False)
        self.delay.start()

    def reset(self):
        self.search.clear()
        self.start.reset()
        self.end.reset()
        self.status.setCurrentIndex(0)
        self.mode.setCurrentIndex(0)
        self.refresh()

    def refresh(self):
        self.delay.stop()
        status_val = self.status.currentText() if self.status.currentIndex() else ""
        mode_val = self.mode.currentText() if self.mode.currentIndex() else ""
        start, end = self.start.value(), self.end.value()
        if end and start > end:
            rows = []
            self.total.setText("The end date must be on or after the start date.")
        else:
            rows = self.db.monitoring_history(self.search.text().strip(), start, end, status_val, mode_val)
            self.total.setText(f"{len(rows):,} monitoring session" + ("" if len(rows) == 1 else "s"))
        self.table.display(rows)
        for button in (self.open_pdf_btn, self.pdf, self.details):
            button.setEnabled(bool(rows))

    def _export_selected(self):
        record = self.table.current_record()
        if record:
            self.export_pdf(record["id"])

    def _open_selected_report(self):
        record = self.table.current_record()
        if not record:
            return
        from pathlib import Path
        report = record.get("report")
        if report and Path(report).is_file():
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(report).resolve())))
        else:
            QMessageBox.information(self, "Report unavailable", "No PDF report file has been generated for this session yet. Click Export PDF to generate one.")

    def show_details(self):
        record = self.table.current_record()
        if not record:
            return
        details = self.db.get_monitoring_session(record["id"])
        if details is None:
            self.refresh()
            QMessageBox.information(self, "Session details", "This session is no longer available.")
            return
        dialog = MonitoringSessionDetails(details, self.open_evidence, self.export_pdf, self)
        dialog.exec()
        dialog.deleteLater()
