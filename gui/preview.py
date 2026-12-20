"""Preview one sheet at a time without requiring an installed printer."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (QDialog, QGraphicsScene, QGraphicsView, QHBoxLayout,
                               QLabel, QMessageBox, QPushButton, QSpinBox, QVBoxLayout)

from gui.pdf_export import documents
from gui.support_confirmation import confirm_release
from reports.printing import page_list, print_pages


class Preview(QDialog):
    def __init__(self, parent, title, pages, *, kind=None):
        super().__init__(parent)
        self.pages = pages
        self.kind = kind
        self.setWindowTitle("Предварительный просмотр — " + title)
        self.resize(1040, 800)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)

        def button(text, slot):
            control = QPushButton(text)
            control.setAutoDefault(False)
            control.clicked.connect(slot)
            bar.addWidget(control)
            return control

        self.previous = button("Назад", self._back)
        self.number = QSpinBox()
        self.number.setRange(1, len(pages))
        self.number.setKeyboardTracking(False)
        self.number.setPrefix("Лист ")
        self.number.setSuffix(f" из {len(pages)}")
        bar.addWidget(self.number)
        self.next = button("Далее", self._forward)
        bar.addStretch()
        self.minus = button("−", lambda: self.zoom(-1))
        self.plus = button("+", lambda: self.zoom(1))
        button("Весь лист", self.fit)
        bar.addStretch()
        self.print_button = button("Печать…", self.print_dialog)
        button("Закрыть", self.reject)
        self.scene = QGraphicsScene(self)
        self.view = QGraphicsView(self.scene)
        self.view.setBackgroundBrush(QColor("#dce4e9"))
        self.view.setRenderHint(QPainter.SmoothPixmapTransform)
        self.view.setDragMode(QGraphicsView.ScrollHandDrag)
        layout.addWidget(self.view)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.number.valueChanged.connect(self.render)
        for key, slot in (("PgUp", self._back), ("PgDown", self._forward), ("Ctrl+P", self.print_dialog)):
            QShortcut(QKeySequence(key), self).activated.connect(slot)
        self.render(1)

    def _back(self):
        self.number.stepDown()

    def _forward(self):
        self.number.stepUp()

    def render(self, number):
        doc, index = self.pages[number-1]
        self.previous.setEnabled(number > 1)
        self.next.setEnabled(number < len(self.pages))
        self.scene.clear()
        self.print_button.setEnabled(False)
        try:
            image = doc.image(index, dpi=144, numbering=(number, len(self.pages)))
            item = self.scene.addPixmap(QPixmap.fromImage(image))
            item.setTransformationMode(Qt.SmoothTransformation)
            self.scene.setSceneRect(item.boundingRect())
            self.fit()
            self.status.setText(f"{doc.sheet.paper}   ·   {doc.width//10} × {doc.height//10} мм   ·   {doc.title}")
            self.print_button.setEnabled(True)
        except Exception as exc:
            self.status.setText(f"Не удалось показать лист {number}. {exc}")

    def fit(self):
        self.level = 0
        self.zoom(0)

    def zoom(self, delta):
        self.level = max(0, min(6, self.level+delta))
        self.minus.setEnabled(self.level > 0)
        self.plus.setEnabled(self.level < 6)
        self.view.fitInView(self.scene.sceneRect(), Qt.KeepAspectRatio)
        factor = 1.35**self.level
        self.view.scale(factor, factor)
        if not self.level:
            self.view.centerOn(self.scene.sceneRect().center())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "level") and not self.level:
            self.fit()

    def print_dialog(self):
        if not self.print_button.isEnabled():
            return
        if not confirm_release(self.parent(), self.kind, preview=self):
            return
        printer = QPrinter(QPrinter.HighResolution)
        printer.setDocName(self.pages[0][0].title)
        layout = self.pages[0][0].page_layout()
        printer.setPageSize(layout.pageSize())
        printer.setPageOrientation(layout.orientation())
        dialog = QPrintDialog(printer, self)
        dialog.setMinMax(1, len(self.pages))
        dialog.setOption(QPrintDialog.PrintPageRange)
        dialog.setOption(QPrintDialog.PrintCurrentPage)
        dialog.setOption(QPrintDialog.PrintSelection, False)
        try:
            if dialog.exec() == QDialog.Accepted:
                count = print_pages(printer, self.pages, self.number.value())
                self.status.setText(f"Отправлено на печать листов — {count}")
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось напечатать документ", str(exc))
        finally:
            dialog.deleteLater()


def preview_dialog(window, kind, title):
    try:
        dialog = Preview(window, title, page_list(documents(window, kind)), kind=kind)
    except Exception as exc:
        QMessageBox.warning(window, "Не удалось подготовить документ", str(exc))
        return
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
