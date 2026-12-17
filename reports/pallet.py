"""One-sheet production card for the selected single-product pallet."""
from datetime import date

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor

from reports import styles
from reports.dimensions import _label, dimensioned_figure, measure, mm
from reports.layout import Document
from reports.projections import TopView


def _composition(part):
    full, short = divmod(part.boxes, part.per_bundle)
    rows = []
    for label, count, boxes in (("Полная", full, part.per_bundle), ("Неполная", 1, short)):
        if count and boxes:
            height = part.height_mm * boxes / part.per_bundle
            size = " × ".join(map(mm, (part.length_mm, part.width_mm, height)))
            rows.append((label, size, boxes, count, count * boxes))
    return rows


def _same_layers(view):
    def signature(layer):
        return sorted((p.x, p.y, p.angle, p.flipped, p.height_mm) for p, _ in layer)

    layers = iter(view.layers.values())
    first = signature(next(layers))
    return all(signature(layer) == first for layer in layers)


def pallet_card(data, picture, *, layer=1, copies=1, warning=""):
    if len(data.parts) != 1 or not 1 <= layer <= len(data.levels) or picture.isNull():
        raise ValueError("Для карты нужна паллета одного изделия с выбранным слоем и общим видом.")
    part, = data.parts
    view = TopView(data)
    levels = data.levels
    z = levels[layer-1]
    dims = measure(view)
    plan = dimensioned_figure(view, z)
    identical = _same_layers(view)
    caption = f"Слой {layer} из {len(levels)}   ·   Пачек в слое {len(view.layers[z])}"
    if len(levels) > 1:
        caption += "   ·   Все слои одинаковы" if identical else "   ·   Слои различаются"
    cargo = " × ".join(map(mm, (dims.cargo.width(), dims.cargo.height(),
                               dims.total_height - dims.base_height)))
    facts = [
        f"Коробок на паллете   {part.boxes}",
        f"Пачек   {part.bundles}     /     Слоёв   {len(levels)}",
        f"Груз   {cargo} мм",
        f"Отметка слоя   {mm(z)} мм от пола",
    ]
    if copies > 1:
        facts.append(f"Одинаковых паллет   {copies}")
    if part.short_boxes:
        facts.append(f"Неполная пачка   {part.short_boxes} из {part.per_bundle}")

    def figure(painter, rect):
        header = min(620, rect.height() * 0.30)
        if header < 410:
            raise ValueError("Слишком длинная подпись для карты A4. Сократите название проекта.")
        x, y, w = rect.left(), rect.top(), rect.width()
        area = QRectF(x, y, w*0.43, header)
        target = QRectF(picture.rect())
        target.setSize(target.size().scaled(area.size(), Qt.KeepAspectRatio))
        target.moveCenter(area.center())
        painter.drawImage(target, picture)
        start = y + (header - 65*len(facts))/2
        for i, fact in enumerate(facts):
            line = QRectF(x+w*0.43, start+i*65, w*0.57, 64)
            if i < 2:
                painter.fillRect(line, QColor(styles.HEADER))
            _label(painter, line, fact, styles.INK, i < 2)
        band = QRectF(x, y+header+10, w, 62)
        painter.fillRect(band, QColor(styles.STRIPE))
        _label(painter, band, caption, styles.INK, True)
        plan(painter, rect.adjusted(0, header+90, 0, 0))

    title = f"Карта укладки   /   Паллета № {data.number}"
    if copies > 1:
        title = f"Карта укладки   /   Паллеты № 1–{copies}"
    footer = f"{date.today():%d.%m.%Y}   ·   Размеры в мм   ·   Передний край внизу"
    if part.short_boxes and layer == len(levels):
        footer += "\nШтриховка — неполная пачка"
    if warning:
        footer += "\nВнимание! " + warning
    doc = Document(title, data.project,
                   [("Пачка", 2), ("Размеры, мм", 3.2), ("Кор./пач.", 1.6),
                    ("Пачек", 1.4), ("Коробок", 1.6)],
                   _composition(part), figure=figure, aspect=0.75,
                   orientation="portrait", footer=footer)
    if len(doc.pages) != 1:
        raise ValueError("Состав паллеты не помещается на одном листе A4.")
    return doc
