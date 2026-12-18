"""One-sheet production card for the selected single-product pallet."""
from datetime import date

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor

from reports import styles
from reports.dimensions import _label, dimensioned_figure, measure, mm
from reports.layout import Document, Sheet
from reports.labels import legend
from reports.layers import group_layers
from reports.projections import TopView


def _composition(part):
    full, short = divmod(part.boxes, part.per_bundle)
    rows = []
    for label, count, boxes in (("Полная", full, part.per_bundle), ("Неполная", 1, short)):
        if count and boxes:
            height = part.height_mm * boxes / part.per_bundle
            size = " × ".join(map(mm, (part.length_mm, part.width_mm, height)))
            rows.append((f"{part.item+1:02d} · {label}", size, boxes, count, count * boxes))
    return rows


def pallet_card(data, picture, *, layer=1, copies=1, warning="", sheet=Sheet()):
    if len(data.parts) != 1 or not 1 <= layer <= len(data.levels) or picture.isNull():
        raise ValueError("Для карты нужна паллета одного изделия с выбранным слоем и общим видом.")
    part, = data.parts
    view = TopView(data)
    levels = data.levels
    z = levels[layer-1]
    dims = measure(view)
    plan = dimensioned_figure(view, z)
    groups = group_layers(view)
    code = next(g.code for g in groups if layer in g.numbers)
    caption = f"Слой {layer} из {len(levels)}   ·   Пачек в слое {len(view.layers[z])}"
    if len(levels) > 1:
        caption += "   ·   Все слои одинаковы" if len(groups) == 1 else "   ·   Слои различаются"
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

    figure = card_figure(picture, facts, caption, plan)
    title = f"Карта укладки   /   Паллета № {data.number}"
    if copies > 1:
        title = f"Карта укладки   /   Паллеты № 1–{copies}"
    title += f"   /   Схема {code}"
    footer = f"{date.today():%d.%m.%Y}   ·   Размеры в мм   ·   Передний край внизу"
    footer += "\n" + legend(view.layers[z])
    if part.short_boxes and layer == len(levels):
        footer += "\nШтриховка — неполная пачка"
    if warning:
        footer += "\nВнимание! " + warning
    doc = Document(title, data.project,
                   [("Поз. · Пачка", 2.5), ("Размеры, мм", 3.2), ("Кор./пач.", 1.6),
                    ("Пачек", 1.4), ("Коробок", 1.6)],
                   _composition(part), figure=figure, aspect=0.75,
                   min_figure=1000 if sheet.orientation == "landscape" else 1360,
                   paper=sheet.paper, orientation=sheet.orientation, footer=footer)
    if len(doc.pages) != 1:
        raise ValueError("Состав паллеты не помещается на одном листе. Выберите больший формат.")
    return doc


def card_figure(picture, facts, caption, plan):
    def figure(painter, rect):
        x, y, w = rect.left(), rect.top(), rect.width()
        if rect.width() > rect.height()*1.45:
            # Put the picture above its facts beside the plan on wide sheets.
            band = QRectF(x, y, w, 62)
            column = w*0.38
            area = QRectF(x, y+90, column, rect.height()-110-65*len(facts))
            start = area.bottom()+20
            plan_rect = rect.adjusted(column+40, 80, 0, 0)
        else:
            header = min(800, rect.height()-1010, max(410, rect.height()*0.30))
            if header < 65*len(facts):
                raise ValueError("Сократите название проекта или выберите больший лист.")
            area = QRectF(x, y, w*0.43, header)
            start = y + (header - 65*len(facts))/2
            band = QRectF(x, y+header+10, w, 62)
            plan_rect = rect.adjusted(0, header+90, 0, 0)
            x, column = x+w*0.43, w*0.57
        target = QRectF(picture.rect())
        target.setSize(target.size().scaled(area.size(), Qt.KeepAspectRatio))
        target.moveCenter(area.center())
        painter.drawImage(target, picture)
        for i, fact in enumerate(facts):
            line = QRectF(x, start+i*65, column, 64)
            if i < 2:
                painter.fillRect(line, QColor(styles.HEADER))
            _label(painter, line, fact, styles.INK, i < 2)
        painter.fillRect(band, QColor(styles.STRIPE))
        _label(painter, band, caption, styles.INK, True)
        plan(painter, plan_rect)

    return figure
