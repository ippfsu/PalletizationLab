"""Convert plan geometry to Qt coordinates with Y pointing up in the model."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainterPath


def outline_path(shape):
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    for ring in (shape.exterior, *shape.interiors):
        first, *points = ring.coords
        path.moveTo(first[0], -first[1])
        for x, y in points:
            path.lineTo(x, -y)
        path.closeSubpath()
    return path
