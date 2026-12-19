"""Production card for one calculated mixed pallet, with a plan at a chosen Z."""
from datetime import date

from PySide6.QtGui import QColor

from visualization.pallet_scene import mixed_color
from reports.dimensions import dimensioned_figure, measure, mm
from reports.labels import legend
from reports.layout import Document, Sheet
from reports.pallet import card_figure
from reports.projections import TopView


def composition(data):
    for part in data.parts:
        size = " × ".join(map(mm, (part.length_mm, part.width_mm, part.height_mm)))
        name = part.name
        if part.kit:
            name += f" · комплект № {part.kit}"
        full, short = divmod(part.boxes, part.per_bundle)
        if full + bool(short) != part.bundles:
            raise ValueError(f"Проверьте количество пачек позиции {part.item+1}.")
        if full:
            yield (f"{part.item+1:02d}", name, size, part.per_bundle, full, full*part.per_bundle)
        if short:
            height = part.height_mm * short / part.per_bundle
            size = " × ".join(map(mm, (part.length_mm, part.width_mm, height)))
            yield (f"{part.item+1:02d}", name + " · неполная", size, short, 1, short)
    yield ("", "Итого на паллете", "", "", len(data.positions), data.boxes)


def mixed_card(data, picture, *, level=1, group=1, copies=1, warning="", sheet=Sheet()):
    levels = data.levels
    if not 1 <= level <= len(levels) or picture.isNull():
        raise ValueError("Выберите паллету с рассчитанной раскладкой.")
    z = levels[level-1]
    view = TopView(data)
    dims = measure(view)
    size = " × ".join(map(mm, (dims.cargo.width(), dims.cargo.height(),
                               dims.total_height-dims.base_height)))
    facts = [f"Коробок на паллете   {data.boxes}",
             f"Пачек   {len(data.positions)}     /     Позиций   {len(data.parts)}",
             f"Груз   {size} мм"]
    if data.height_limit_mm is not None:
        facts.append(f"Предел с паллетой   {mm(data.height_limit_mm)} мм")
    caption = f"Слой {level} из {len(levels)}   ·   Пачек в слое {len(view.layers[z])}"
    footer = f"{date.today():%d.%m.%Y}   ·   Размеры в мм   ·   Передний край внизу\n"
    footer += legend(view.layers[z])
    if any(part.short_boxes for part in data.parts):
        footer += "\nШтриховка — неполная пачка. Сверху ничего не ставить."
    if warning:
        footer += "\nВнимание! " + warning
    colors = {f"{p.item+1:02d}": QColor(mixed_color(p.item)).lighter(125) for p in data.parts}
    title = (f"Сборная паллета № {data.number}" if copies == 1
             else f"Сборные паллеты № {data.number}–{data.number+copies-1}")
    return Document(f"{title}   /   Группа {group}", data.project,
                    [("Поз.", 1), ("Изделие", 3.6), ("Пачка, мм", 3.2), ("Кор./пач.", 1.7),
                     ("Пачек", 1.5), ("Коробок", 1.9)], composition(data),
                    figure=card_figure(picture, facts, caption, dimensioned_figure(view, z)),
                    row_colors=colors, aspect=0.75, min_figure=1000 if sheet.orientation == "landscape" else 1360,
                    paper=sheet.paper, orientation=sheet.orientation, footer=footer)
