"""Orthographic top views in pallet coordinates, independent of the VTK camera."""
from collections import defaultdict

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QTransform
from shapely.geometry import box

from geometry.orientation import orient
from reports import styles
from reports.data import PalletData
from visualization.outline import outline_path
from visualization.pallet_scene import mixed_color


class TopView:
    """One common frame for every elevation, including asymmetric overhangs."""

    def __init__(self, data: PalletData):
        length, width, _ = data.base_mm
        self.data = data
        self.deck = QRectF(0, -width, length, width)
        self.bounds = QRectF(self.deck)
        self.paths = {}
        self.layers = defaultdict(list)
        profiles = {}
        for part in data.parts:
            if part.profile is None and part.dxf_source:
                raise ValueError("Отсутствует геометрия DXF.")
            profiles[part.item] = (part.profile if part.profile is not None
                                   else box(0, 0, part.length_mm, part.width_mm))
        for pos in data.positions:
            key = pos.item, pos.angle, pos.flipped
            if key not in self.paths:
                shape = orient(profiles[pos.item], pos.angle, pos.flipped)
                self.paths[key] = outline_path(shape)
            path = self.paths[key]
            self.layers[pos.z].append((pos, path))
            self.bounds = self.bounds.united(path.boundingRect().translated(pos.x, -pos.y))

    @property
    def aspect(self):
        return self.bounds.width() / self.bounds.height()

    def transform(self, rect):
        # Allow for the outside half of the stroke in document units.
        frame = rect.adjusted(6, 6, -6, -6)
        if frame.isEmpty():
            raise ValueError("Недостаточно места для схемы паллеты.")
        scale = min(frame.width()/self.bounds.width(), frame.height()/self.bounds.height())
        center = self.bounds.center()
        return QTransform(scale, 0, 0, scale, frame.center().x()-scale*center.x(),
                          frame.center().y()-scale*center.y())

    def figure(self, elevation):
        """Return a Document drawing callback for the specified Z in millimetres."""
        if elevation not in self.layers:
            raise ValueError("Нет пачек на выбранной высоте.")

        def draw(painter, rect):
            transform = self.transform(rect)
            scale = transform.m11()
            painter.save()
            try:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setTransform(transform, True)
                painter.fillRect(self.deck, QColor("#f5f2eb"))
                painter.setPen(QPen(QColor(styles.INK), 2.5/scale))
                for pos, path in self.layers[elevation]:
                    painter.setBrush(QColor(mixed_color(pos.item)).lighter(125))
                    painter.drawPath(path.translated(pos.x, -pos.y))
                # Keep the reference edge visible even under overhanging cargo.
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(styles.ACCENT), 4/scale, Qt.DashLine))
                painter.drawRect(self.deck)
            finally:
                painter.restore()

        return draw
