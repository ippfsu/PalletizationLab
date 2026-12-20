"""Plan dimensions. Coordinates stay in mm until the final page transform."""
from dataclasses import dataclass
from math import isfinite

from PySide6.QtCore import QLineF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen, QTransform

from reports import styles
from reports.projections import TopView
from reports.labels import draw_marks

EPS = 1e-7
SIDES = ("Слева", "Справа", "Спереди", "Сзади")


def mm(value):
    """Use a decimal comma. Do not silently round a small clearance to zero."""
    if not isfinite(value):
        raise ValueError("Некорректный размер.")
    if abs(value) <= EPS:
        return "0"
    digits = 7 if abs(value) < 0.01 else 2
    return f"{value:.{digits}f}".rstrip("0").rstrip(".").replace(".", ",")


@dataclass(frozen=True)
class Dimensions:
    cargo: QRectF
    deck: QRectF
    limit: float
    base_height: float
    total_height: float
    width_limit: float | None = None

    def allowance(self, index):
        return self.limit if index < 2 or self.width_limit is None else self.width_limit

    @property
    def margins(self):
        """Positive inside, negative outside. Front is model Y=0, bottom on paper."""
        return (self.cargo.left() - self.deck.left(), self.deck.right() - self.cargo.right(),
                self.deck.bottom() - self.cargo.bottom(), self.cargo.top() - self.deck.top())

    @property
    def requirement(self):
        if self.width_limit is not None and self.width_limit != self.limit:
            return f"Свес (+) / отступ (−)   Д {mm(self.limit)} · Ш {mm(self.width_limit)} мм"
        if self.limit < 0:
            return f"Отступ от каждого края не менее {mm(-self.limit)} мм"
        if self.limit > 0:
            return f"Свес с каждой стороны до {mm(self.limit)} мм"
        return "Свес не допускается"

    def side(self, index):
        value = self.margins[index]
        if abs(value) <= EPS:
            return "по краю"
        # Preserve the difference if rounding would conceal a boundary violation.
        limit = self.allowance(index)
        if value < -limit - EPS and mm(abs(value)) == mm(abs(limit)):
            number = f"{abs(value):.7f}".rstrip("0").rstrip(".").replace(".", ",")
        else:
            number = mm(abs(value))
        return ("свес " if value < 0 else "отступ ") + number


def measure(view: TopView, elevation=None):
    """Measure only material, excluding the deck and the empty part of the frame."""
    layers = view.layers.values() if elevation is None else (view.layers.get(elevation, ()),)
    cargo = QRectF()
    for layer in layers:
        for pos, path in layer:
            cargo = cargo.united(path.boundingRect().translated(pos.x, -pos.y))
    if cargo.isEmpty():
        raise ValueError("Нет пачек для измерения.")
    data = view.data
    return Dimensions(cargo, QRectF(view.deck), data.overhang_limit_mm,
                      data.base_mm[2], data.height_mm, data.width_overhang_mm)


def _label(painter, rect, text, color, bold=False):
    for size in (10, 9, 8):
        face = styles.font(size, bold)
        metrics = QFontMetricsF(face)
        if metrics.horizontalAdvance(text) <= rect.width()-6 and metrics.height() <= rect.height():
            painter.setFont(face)
            painter.setPen(QColor(color))
            painter.drawText(rect, Qt.AlignCenter, text)
            return
    raise ValueError("Недостаточно места для размерной подписи. Увеличьте область схемы.")


def _line(painter, frame, shape, value, name, direction):
    """One external dimension lane. Ticks stay at the true projected endpoints."""
    color = styles.ACCENT if direction > 0 else styles.INK
    y = (frame.bottom() if direction > 0 else frame.top()) + direction*44
    edge = shape.bottom() if direction > 0 else shape.top()
    a, b = shape.left(), shape.right()
    painter.setPen(QPen(QColor(color), 2))
    painter.drawLine(QLineF(a, y, b, y))
    for x in (a, b):
        painter.drawLine(QLineF(x, edge+direction*5, x, y+direction*10))
        painter.drawLine(QLineF(x-8, y+8, x+8, y-8))
    # Shift a long label away from the page edge without moving the ticks.
    width = min(frame.width(), 440)
    center = max(frame.left()+width/2, min((a+b)/2, frame.right()-width/2))
    rect = QRectF(center-width/2, y + direction*40 - 27, width, 54)
    _label(painter, rect, f"{name}  {mm(value)}", color, True)


def dimensioned_figure(view: TopView, elevation, *, step_height=None, step_number=None):
    """Document callback. Draw the selected level and the complete pallet height."""
    draw = view.figure(elevation, previous=step_height is not None)
    dims = measure(view, elevation)
    after = "Высота после шага" if step_number is None else f"Высота после шага {step_number} —"

    def paint(painter, rect):
        sidebar = rect.width() >= 2700 and rect.width() > 2*rect.height()
        inner = (rect.adjusted(120, 120, -1220, -120) if sidebar
                 else rect.adjusted(120, 120, -120, -445))
        if inner.width() < 350 or inner.height() < 350:
            raise ValueError("Недостаточно места для схемы с размерами.")
        transform = view.transform(inner)
        painter.save()
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            draw(painter, inner)
            missing = draw_marks(painter, view, elevation, transform)
            for vertical in (False, True):
                painter.save()
                try:
                    if vertical:
                        painter.rotate(-90)
                    frame = transform.mapRect(view.bounds)
                    for shape, name, direction in ((dims.cargo, "Слой", -1),
                                                   (dims.deck, "Паллета", 1)):
                        projected = transform.mapRect(shape)
                        if vertical:
                            # Map page points to the rotated local coordinate system.
                            rotation = QTransform().rotate(90)
                            _line(painter, rotation.mapRect(frame), rotation.mapRect(projected),
                                  shape.height(), name, direction)
                        else:
                            _line(painter, frame, projected, shape.width(), name, direction)
                finally:
                    painter.restore()

            x, y, w = rect.left(), rect.bottom()-255, rect.width()
            if sidebar:
                x, y, w = rect.right()-1080, rect.center().y()-225, 1080
            if missing:
                poses = {(pos.item, pos.angle, pos.flipped) for pos, _ in view.layers[elevation]}
                if len(poses) == 1:
                    item, angle, flipped = next(iter(poses))
                    operation = "П " if flipped else ""
                    note = f"Весь слой — позиция {item+1:02d}   {operation}{angle}°"
                else:
                    if step_height is not None:
                        raise ValueError(f"Не помещаются обозначения пачек на отметке {mm(elevation)} мм.")
                    note = f"Проверьте раскладку! Без обозначений — {missing}."
                _label(painter, QRectF(x, y-62, w, 58), note, "#963710", True)
            if sidebar:
                for i, side in enumerate(SIDES):
                    row = QRectF(x, y+70*i, w, 70)
                    painter.fillRect(row, QColor(styles.STRIPE if i % 2 else styles.HEADER))
                    _label(painter, row.adjusted(0, 0, -w*0.6, 0), side, styles.MUTED)
                    failed = dims.margins[i] < -dims.allowance(i) - EPS
                    text = ("! " if failed else "") + dims.side(i)
                    _label(painter, row.adjusted(w*0.4, 0, 0, 0), text, "#963710" if failed else styles.INK, True)
                _label(painter, QRectF(x, y+300, w, 60), dims.requirement, styles.INK)
                height = (f"{after} {mm(step_height)} мм" if step_height is not None
                          else f"Высота с паллетой {mm(dims.total_height)} мм")
                _label(painter, QRectF(x, y+370, w, 60), height, styles.INK, True)
                _label(painter, QRectF(x, y+430, w, 60), f"Основание {mm(dims.base_height)} мм", styles.INK)
                return
            painter.fillRect(QRectF(x, y, w, 120), QColor(styles.STRIPE))
            for i, side in enumerate(SIDES):
                col = QRectF(x+i*w/4, y, w/4, 56)
                _label(painter, col, side, styles.MUTED)
                failed = dims.margins[i] < -dims.allowance(i) - EPS
                text = ("! " if failed else "") + dims.side(i)
                _label(painter, col.translated(0, 52), text, "#963710" if failed else styles.INK, True)
            _label(painter, QRectF(x, y+127, w, 60), dims.requirement, styles.INK)
            height = f"Высота с паллетой {mm(dims.total_height)} мм · основание {mm(dims.base_height)} мм"
            if step_height is not None:
                height = f"{after} {mm(step_height)} мм · основание {mm(dims.base_height)} мм"
            _label(painter, QRectF(x, y+190, w, 60), height, styles.INK)
        finally:
            painter.restore()

    return paint
