"""Qt worker and progress dialog for cooperative optimizer jobs."""

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QPushButton, QVBoxLayout

from optimization.search_control import SearchControl


class CalculationWorker(QThread):
    progress = Signal(int, str)

    def __init__(self, parent, calculate, limit_seconds):
        super().__init__(parent)
        self.calculate = calculate
        self.limit_seconds = limit_seconds
        self.control = SearchControl(on_progress=self.progress.emit)
        self.result = None
        self.error = None

    def run(self):
        try:
            self.control.start_timer(self.limit_seconds)
            self.result = self.calculate(control=self.control)
        except Exception as exc:
            self.error = exc


class CalculationProgress(QDialog):
    def __init__(self, parent, title, worker):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(360)
        self.worker = worker
        layout = QVBoxLayout(self)
        self.label = QLabel("Подготовка расчёта…")
        self.bar = QProgressBar()
        self.cancel_button = QPushButton("Отменить")
        self.cancel_button.clicked.connect(self.reject)
        self.worker.progress.connect(self.update_progress)
        for widget in (self.label, self.bar, self.cancel_button):
            layout.addWidget(widget)

    def update_progress(self, percent, message):
        self.bar.setValue(percent)
        if self.cancel_button.isEnabled():
            self.label.setText(message)

    def reject(self):
        self.worker.control.cancel()
        self.cancel_button.setEnabled(False)
        self.label.setText("Остановка расчёта…")
