"""On-device alerts. Deliver signals only to GUI-thread receivers."""
from PySide6.QtCore import QObject, Slot


class NotificationService(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.latest = None

    @Slot(dict)
    def update(self, state):
        self.window.live.update_state(state)
        session = state.get("session") or {}
        alerts = session.get("alerts")
        if alerts and alerts[-1]["id"] != self.latest:
            self.latest = alerts[-1]["id"]
            self.window.statusBar().showMessage(f"{session['id']}    •    {alerts[-1]['name']}", 10000)
            if self.window.stack.currentIndex() != 5:
                self.window.buttons[5].setText("  Alerts    •")
            else:
                self.window.alerts.refresh()
        if self.window.stack.currentIndex() == 2:
            if hasattr(self.window, "monitoring_history"):
                self.window.monitoring_history.refresh()
        elif session and session.get("status") != "ACTIVE" and self.window.stack.currentIndex() == 1:
            self.window.history.refresh()
