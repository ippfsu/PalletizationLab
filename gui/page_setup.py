"""Session-wide paper choice for production documents."""
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel

from reports.layout import Sheet


def configure(window):
    dialog = QDialog(window)
    dialog.setWindowTitle("Параметры листа")
    form = QFormLayout(dialog)
    paper = QComboBox()
    paper.addItems(["A4", "A3"])
    paper.setCurrentText(window.sheet.paper)
    orientation = QComboBox()
    for title, value in (("Авто", "auto"), ("Книжная", "portrait"), ("Альбомная", "landscape")):
        orientation.addItem(title, value)
    orientation.setCurrentIndex(orientation.findData(window.sheet.orientation))
    form.addRow("Формат", paper)
    form.addRow("Ориентация", orientation)
    form.addRow(QLabel("Авто — книжная для паллет, альбомная для кузова.\n"
                       "Выбор действует для карт и схем до закрытия окна."))
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    try:
        if dialog.exec():
            window.sheet = Sheet(paper.currentText(), orientation.currentData())
            window.statusBar().showMessage(f"Листы отчётов — {paper.currentText()}, {orientation.currentText()}")
    finally:
        dialog.deleteLater()
