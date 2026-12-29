from PySide6.QtWidgets import QWidget,QVBoxLayout,QFormLayout,QCheckBox,QSpinBox,QPushButton,QLabel
from services.operational_settings import load,save,LIMITS


class OperationalSettings(QWidget):
    def __init__(self,db,section):
        super().__init__()
        self.db,self.section=db,section
        layout=QVBoxLayout(self)
        self.status=QLabel('Changes apply on the next monitoring start.')
        self.status.setWordWrap(True);layout.addWidget(self.status)
        form=QFormLayout();layout.addLayout(form);self.fields={}
        for key,value in load(db)[section].items():
            if type(value) is bool:
                field=QCheckBox();field.setChecked(value)
            else:
                field=QSpinBox();field.setRange(*LIMITS[key]);field.setValue(value)
            self.fields[key]=field;form.addRow(key.replace('_',' ').title(),field)
        button=QPushButton('Save');button.clicked.connect(self.save);layout.addWidget(button)
        layout.addStretch()

    def save(self):
        settings=load(self.db)
        settings[self.section]={k:f.isChecked() if isinstance(f,QCheckBox) else f.value() for k,f in self.fields.items()}
        try:save(self.db,settings);self.status.setText('Saved. Applies on next monitoring start.')
        except (ValueError,OSError) as exc:self.status.setText(str(exc))
