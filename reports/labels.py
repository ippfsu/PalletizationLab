"""Print-size position markings on the material of oriented top-view profiles."""
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPen

from reports import styles


def legend(layer):
    text = "01 — номер позиции. При 0° стрелка направлена вправо. Поворот против часовой стрелки."
    if any(p.flipped for p, _ in layer):
        text += "\nП — перевернуть вокруг горизонтальной оси, затем повернуть."
    return text


@dataclass(frozen=True)
class Mark:
    rect: QRectF
    lines: tuple[str, ...]
    size: int
    arrow: bool


def _variants(pos):
    code = f"{pos.item+1:02d}"
    angle = ("П " if pos.flipped else "") + f"{pos.angle}°"
    for size in (10, 9, 8):
        metrics = QFontMetricsF(styles.font(size, True))
        for lines, arrow in (((code, angle), True), ((code+"  "+angle,), False),
                             ((code, angle), False)):
            width = max(metrics.horizontalAdvance(line) for line in lines)
            yield lines, size, arrow, width + (62 if arrow else 14), metrics.height()*len(lines)+10


def _fit(pos, path, scale, forbidden):
    """Choose an internal rectangle in physical page units, respecting holes and deck edges."""
    bounds = path.boundingRect()
    fractions = (0.5, 0.25, 0.75, 0.125, 0.875, 0.375, 0.625, 0.0625, 0.9375)
    for lines, size, arrow, width, height in _variants(pos):
        w, h = (width+12)/scale, (height+12)/scale
        if w > bounds.width() or h > bounds.height():
            continue
        for fy in fractions:
            for fx in fractions:
                rect = QRectF(bounds.left() + (bounds.width()-w)*fx,
                              bounds.top() + (bounds.height()-h)*fy, w, h)
                if any(rect.intersects(edge) for edge in forbidden):
                    continue
                if path.contains(rect):
                    return Mark(QRectF(rect.x()*scale+6, rect.y()*scale+6,
                                       width, height), lines, size, arrow)
    return None


def _draw(painter, mark, angle, short):
    rect = mark.rect
    if short:
        painter.fillRect(rect, Qt.white)
    painter.setPen(QColor(styles.INK))
    painter.setFont(styles.font(mark.size, True))
    text = rect.adjusted(0, 0, -48 if mark.arrow else 0, 0)
    painter.drawText(text, Qt.AlignCenter, "\n".join(mark.lines))
    if mark.arrow:
        painter.translate(rect.right()-25, rect.center().y())
        painter.rotate(-angle)
        painter.setPen(QPen(QColor(styles.INK), 4, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(-16, 0), QPointF(16, 0))
        for y in (-10, 10):
            painter.drawLine(QPointF(5, y), QPointF(16, 0))


def draw_marks(painter, view, elevation, transform):
    """Reuse label placement for copies of a profile. Return the number left unmarked."""
    deck = view.deck
    scale = transform.m11()
    pad = 3/scale
    edges = [QRectF(x-pad, deck.top(), 2*pad, deck.height()) for x in (deck.left(), deck.right())]
    edges += [QRectF(deck.left(), y-pad, deck.width(), 2*pad) for y in (deck.top(), deck.bottom())]
    cache = {}
    missing = 0
    for pos, path in view.layers[elevation]:
        key = pos.item, pos.angle, pos.flipped
        if key not in cache:
            cache[key] = _fit(pos, path, scale, ())
        mark = cache[key]
        origin = transform.map(QPointF(pos.x, -pos.y))
        if mark and any(mark.rect.translated(origin).intersects(transform.mapRect(e)) for e in edges):
            mark = _fit(pos, path, scale, [e.translated(-pos.x, pos.y) for e in edges])
        if mark is None:
            missing += 1
            continue
        painter.save()
        try:
            painter.translate(origin)
            if key in view.straps:
                painter.fillRect(mark.rect, view.fills[pos.item])
            _draw(painter, mark, pos.angle, pos.height_mm < view.heights[pos.item]-1e-7)
        finally:
            painter.restore()
    return missing
