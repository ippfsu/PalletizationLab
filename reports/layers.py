"""One dimensioned plan per distinct single-product layer, in first-use order."""
from dataclasses import dataclass, replace
from datetime import date

from reports.dimensions import dimensioned_figure, mm
from reports.layout import Document, Sheet
from reports.labels import legend
from reports.projections import TopView


@dataclass(frozen=True)
class LayerGroup:
    code: str
    numbers: tuple[int, ...]
    elevations: tuple[float, ...]
    bundles: int
    boxes: int
    short_boxes: int


def scheme_code(index):
    code = ""
    while index:
        index, letter = divmod(index-1, 26)
        code = chr(65+letter) + code
    return code


def layer_signature(layer):
    """Ignore elevation and drawing order, but preserve every physical difference."""
    return tuple(sorted((p.item, p.x, p.y, p.angle, p.flipped, p.height_mm) for p, _ in layer))


def group_layers(view):
    """Match exact placements, including the location of a short bundle."""
    if len(view.data.parts) != 1 or not view.layers:
        raise ValueError("Для послойных схем нужна паллета одного изделия.")
    part, = view.data.parts
    groups = {}
    for number, z in enumerate(sorted(view.layers), 1):
        key = layer_signature(view.layers[z])
        groups.setdefault(key, []).append((number, z))
    result = []
    for index, (key, occurrences) in enumerate(groups.items(), 1):
        numbers, elevations = zip(*occurrences)
        short = part.short_boxes if numbers[-1] == len(view.layers) else 0
        boxes = (len(key) - bool(short)) * part.per_bundle + short
        result.append(LayerGroup(scheme_code(index), numbers, elevations, len(key), boxes, short))
    if sum(g.boxes * len(g.numbers) for g in result) != part.boxes:
        raise ValueError("Количество коробок по слоям не совпадает с составом паллеты.")
    return result


def _numbers(numbers):
    if len(numbers) <= 8:
        return ", ".join(map(str, numbers))
    step = numbers[1] - numbers[0]
    if all(b-a == step for a, b in zip(numbers, numbers[1:])):
        suffix = "" if step == 1 else f" с шагом {step}"
        return f"{numbers[0]}–{numbers[-1]}{suffix}"
    return "см. таблицу"


def layer_documents(data, *, copies=1, warning="", sheet=Sheet()):
    view = TopView(data)
    groups = group_layers(view)
    part, = data.parts
    pallet = f"Паллета № {data.number}" if copies == 1 else f"Паллеты № 1–{copies}"
    sequence = [""] * len(view.layers)
    for group in groups:
        for n in group.numbers:
            sequence[n-1] = group.code
    if len(sequence) <= 16:
        order = " → ".join(sequence)
    else:
        order = f"по номерам слоёв от 1 до {len(sequence)}"
    docs = []
    for group in groups:
        title = f"Схема {group.code}   /   {pallet}"
        poses = {(pos.angle, pos.flipped) for pos, _ in view.layers[group.elevations[0]]}
        if len(poses) == 1:
            angle, flipped = next(iter(poses))
            orientation = ("Перевернуть, затем повернуть на " if flipped else "Поворот ") + f"{angle}°"
        else:
            orientation = "Разные ориентации пачек"
        subtitle = (f"{data.project}\nСнизу вверх   {order}\n"
                    f"Номера слоёв   {_numbers(group.numbers)}   ·   Всего {len(group.numbers)}   ·   {orientation}")
        footer = f"{date.today():%d.%m.%Y}   ·   Размеры в мм   ·   Передний край внизу"
        footer += "\n" + legend(view.layers[group.elevations[0]])
        if group.short_boxes:
            footer += f"\nШтриховка — неполная пачка, коробок {group.short_boxes} из {part.per_bundle}"
        if warning:
            footer += "\nВнимание! " + warning
        rows = [(n, mm(z), group.bundles, group.boxes)
                for n, z in zip(group.numbers, group.elevations)]
        doc = Document(title, subtitle,
                       [("Слой", 1), ("Отметка от пола, мм", 2.4), ("Пачек в слое", 1.6),
                        ("Коробок в слое", 1.9)], rows, footer=footer,
                       figure=dimensioned_figure(view, group.elevations[0]),
                       paper=sheet.paper, orientation=sheet.orientation, aspect=0.95, min_figure=930)
        docs.append((group, doc))
    # A short last layer and a repeated layer must share the same drawing scale.
    height = min(doc.pages[0].figure_height for _, doc in docs)
    for _, doc in docs:
        doc.pages[0] = replace(doc.pages[0], figure_height=height)
    return docs
