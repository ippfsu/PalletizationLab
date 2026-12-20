"""Plan view of the truck floor and the loaded pallet envelopes."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView


class TruckPlan(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.has_report = False
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QBrush(QColor("white")))
        self.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAccessibleName("Вид сверху на кузов")

    def fit_plan(self):
        if self.has_report:
            factor = max(1, self.viewport().width()-2) / self.sceneRect().width()
            self.resetTransform()
            self.scale(factor, factor)
        elif not self.sceneRect().isEmpty():
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_plan()

    def show_report(self, image, rects):
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            raise MemoryError("Недостаточно памяти для схемы.")
        scene = self.scene()
        scene.clear()
        scene.addPixmap(pixmap).setTransformationMode(Qt.SmoothTransformation)
        for rect, tip in zip(rects, self.tips):
            scene.addRect(rect, QPen(Qt.NoPen), QBrush(Qt.transparent)).setToolTip(tip)
        self.has_report = True
        self.setSceneRect(QRectF(image.rect()))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.fit_plan()
        self.verticalScrollBar().setValue(0)

    def draw(self, length, width, placements=(), numbers=()):
        self.has_report = False
        self.tips = []
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scene = self.scene()
        scene.clear()
        pen = QPen(QColor("#405065"))
        pen.setCosmetic(True)
        scene.addRect(0, 0, length, width, pen, QBrush(QColor("#edf1f6")))
        color = {False: QColor("#9ec4e5"), True: QColor("#e6bc82")}
        for number, item in enumerate(placements, 1):
            pallet = scene.addRect(item.x_mm, width - item.top, item.length_mm,
                                   item.width_mm, pen, QBrush(color[item.rotated]))
            if numbers:
                number = numbers[number-1]
            angle = 90 if item.rotated else 0
            pallet.setToolTip(f"Паллета {number} · {angle}°\n"
                              f"X: {item.x_mm:.2f} мм · Y: {item.y_mm:.2f} мм")
            self.tips.append(pallet.toolTip())
        margin = max(length, width) * 0.025
        self.setSceneRect(QRectF(-margin, -margin, length + 2 * margin, width + 2 * margin))
        self.fit_plan()
