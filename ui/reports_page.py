from datetime import date
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget,QVBoxLayout,QFormLayout,QComboBox,QLineEdit,QPushButton,QLabel,QFileDialog


class ReportsPage(QWidget):
    requested=Signal(str,str,str)
    def __init__(self):
        super().__init__()
        layout=QVBoxLayout(self)
        layout.addWidget(QLabel('PDF audit reports',objectName='title'))
        form=QFormLayout();layout.addLayout(form)
        self.kind=QComboBox();self.kind.addItems(['monitoring','combined','visit','daily','weekly','monthly','rfid','violations','health'])
        self.reference=QLineEdit(date.today().isoformat())
        form.addRow('Report',self.kind);form.addRow('Session / visit ID or starting date (YYYY-MM-DD)',self.reference)
        button=QPushButton('Generate PDF');button.clicked.connect(self.generate);layout.addWidget(button)
        self.progress = QLabel('Ready')
        layout.addWidget(self.progress)
        layout.addWidget(QLabel('Reports use persisted observations and local evidence. No external delivery.'))
        layout.addStretch()

    def generate(self):
        path,_=QFileDialog.getSaveFileName(self,'Save PDF report','VaultGuardAI.pdf','PDF (*.pdf)')
        if path:
            self.progress.setText('Generating report...')
            self.requested.emit(self.kind.currentText(),self.reference.text().strip(),path)


class PeriodReportPage(QWidget):
    requested = Signal(str, str, str)

    def __init__(self, kind):
        super().__init__()
        self.kind = kind
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(kind.title() + ' Reports', objectName='title'))
        form = QFormLayout(); layout.addLayout(form)
        self.reference = QLineEdit(date.today().isoformat())
        form.addRow('Starting date (YYYY-MM-DD)', self.reference)
        self.progress = QLabel('Ready')
        button = QPushButton('Generate PDF')
        button.clicked.connect(self.generate)
        layout.addWidget(button); layout.addWidget(self.progress); layout.addStretch()

    def generate(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Save PDF report',
                                              self.kind + '-' + self.reference.text().strip() + '.pdf', 'PDF (*.pdf)')
        if path:
            self.progress.setText('Generating report…')
            self.requested.emit(self.kind, self.reference.text().strip(), path)
