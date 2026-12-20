"""Paginate the truck overview between rows, repeating the floor and warnings."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter

from reports import styles
from reports.layout import Sheet, SheetDocument


class TruckOverview(SheetDocument):
    title = "Схема загрузки автомобиля с 3D-видами"

    def __init__(self, overview, sheet, header, rows, stride):
        self.overview = overview
        self.header = header
        self.stride = stride
        landscape = sheet.orientation != "portrait"
        self.sheet = Sheet(sheet.paper, "landscape" if landscape else "portrait")
        short, long = (2100, 2970) if sheet.paper == "A4" else (2970, 4200)
        self.width, self.height = (long, short) if landscape else (short, long)
        available = (self.height-240)*overview.width()/(self.width-160)
        per_page = max(1, int((available-header)//stride))
        self.pages = [(i, min(per_page, rows-i)) for i in range(0, rows, per_page)]

    def paint(self, painter, index, target, *, numbering=None):
        first, count = self.pages[index]
        number, total = numbering or (index+1, len(self.pages))
        painter.save()
        try:
            scale = min(target.width()/self.width, target.height()/self.height)
            painter.translate(target.center().x()-self.width*scale/2,
                              target.center().y()-self.height*scale/2)
            painter.scale(scale, scale)
            painter.fillRect(QRectF(0, 0, self.width, self.height), Qt.white)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            width = self.overview.width()
            height = self.header+count*self.stride
            factor = min((self.width-160)/width, (self.height-240)/height)
            left = (self.width-width*factor)/2
            top = 60
            for y, h in ((0, self.header), (self.header+first*self.stride, count*self.stride)):
                painter.drawImage(QRectF(left, top, width*factor, h*factor), self.overview,
                                  QRectF(0, y, width, h))
                top += h*factor
            painter.setFont(styles.font(9))
            painter.setPen(QColor(styles.INK))
            painter.drawText(QRectF(self.width-520, self.height-180, 400, 60),
                             Qt.AlignRight | Qt.AlignVCenter, f"Лист {number} из {total}")
        finally:
            painter.restore()
