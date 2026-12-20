"""Qt worker and progress dialog for cooperative optimizer jobs."""

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QPushButton, QVBoxLayout

from geometry.dxf_importer import calculation_files
from optimization.search_control import SearchControl, SearchStopped


class CalculationWorker(QThread):
    progress = Signal(int, str)

    def __init__(self, parent, calculate, limit_seconds, prepare=None):
        super().__init__(parent)
        self.calculate = calculate
        self.limit_seconds = limit_seconds
        self.prepare = prepare
        self.control = SearchControl(on_progress=self.search_progress)
        self.scene_control = SearchControl(on_progress=self.scene_progress)
        self.scene = None
        self.result = None
        self.error = None

    @property
    def cancelled(self):
        return self.control.cancelled or self.scene_control.cancelled

    def cancel(self):
        self.control.cancel()
        self.scene_control.cancel()

    def search_progress(self, percent, message):
        self.progress.emit(percent * 60 // 100 if self.prepare else percent, message)

    def scene_progress(self, percent, message):
        start = 60 if self.calculate else 0
        self.progress.emit(start + percent * (95 - start) // 100, message)

    @calculation_files()
    def run(self):
        try:
            self.control.start_timer(self.limit_seconds)
            if self.calculate:
                self.result = self.calculate(control=self.control)
            if self.prepare and not self.cancelled:
                self.scene_control.checkpoint()
                self.scene = self.prepare(self.result, control=self.scene_control)
        except SearchStopped:
            pass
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
        self.worker.cancel()
        self.cancel_button.setEnabled(False)
        self.label.setText("Остановка операции…")
