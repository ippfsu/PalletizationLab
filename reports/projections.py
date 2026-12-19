"""Orthographic top views in pallet coordinates, independent of the VTK camera."""
from collections import defaultdict

from PySide6.QtCore import QLineF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QTransform
from shapely.geometry import box

from geometry.orientation import orient
from reports import styles
from reports.data import PalletData
from visualization.outline import outline_path
from visualization.strap import STRAP_COLOR, strap_span, straps_visible
from visualization.pallet_scene import mixed_color


class TopView:
    """One common frame for every elevation, including asymmetric overhangs."""

    def __init__(self, data: PalletData):
        length, width, _ = data.base_mm
        self.data = data
        self.deck = QRectF(0, -width, length, width)
        self.bounds = QRectF(self.deck)
        self.paths = {}
        self.straps = {}
        self.fills = {part.item: QColor(mixed_color(part.item)).lighter(125) for part in data.parts}
        rectangles = {part.item for part in data.parts if part.rectangular} if straps_visible() else set()
        self.heights = {part.item: part.height_mm for part in data.parts}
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
                if pos.item in rectangles:
                    rect = self.paths[key].boundingRect()
                    axis, start, end = strap_span(rect.width(), rect.height())
                    if axis:
                        rect.setTop(-end)
                        rect.setBottom(-start)
                    else:
                        rect.setLeft(start)
                        rect.setRight(end)
                    self.straps[key] = rect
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

    def figure(self, elevation, *, previous=False):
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
                if previous:
                    painter.setBrush(QColor("#dadde0"))
                    painter.setPen(QPen(QColor("#899097"), 1.7/scale))
                    for z in sorted(self.layers):
                        if z >= elevation:
                            break
                        for pos, path in self.layers[z]:
                            painter.drawPath(path.translated(pos.x, -pos.y))
                painter.setPen(QPen(QColor(styles.INK), 2.5/scale))
                for pos, path in self.layers[elevation]:
                    painter.setBrush(self.fills[pos.item])
                    outline = path.translated(pos.x, -pos.y)
                    painter.drawPath(outline)
                    strap = self.straps.get((pos.item, pos.angle, pos.flipped))
                    if strap is not None:
                        painter.fillRect(strap.translated(pos.x, -pos.y), QColor(STRAP_COLOR))
                    if pos.height_mm < self.heights[pos.item] - 1e-7:
                        _hatch(painter, outline, scale)
                # Keep the reference edge visible even under overhanging cargo.
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(styles.ACCENT), 4/scale, Qt.DashLine))
                painter.drawRect(self.deck)
            finally:
                painter.restore()

        return draw

def _hatch(painter, outline, scale):
    """Mark the short bundle in print units, clipping out DXF holes."""
    painter.save()
    try:
        painter.setClipPath(outline, Qt.IntersectClip)
        painter.setPen(QPen(QColor(styles.MUTED), 2/scale))
        rect = outline.boundingRect()
        x = rect.left() - rect.height()
        while x < rect.right():
            painter.drawLine(QLineF(x, rect.bottom(), x + rect.height(), rect.top()))
            x += 25/scale
    finally:
        painter.restore()
