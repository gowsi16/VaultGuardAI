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
        layout.addWidget(QLabel('Reports use persisted observations and local evidence. No external delivery.'))
        layout.addStretch()

    def generate(self):
        path,_=QFileDialog.getSaveFileName(self,'Save PDF report','VaultGuardAI.pdf','PDF (*.pdf)')
        if path:self.requested.emit(self.kind.currentText(),self.reference.text().strip(),path)
