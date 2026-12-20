"""Top-down insertion in ascending order of bottom elevation."""
from collections import Counter
from dataclasses import replace
from datetime import date

from PySide6.QtGui import QColor
from shapely import affinity, box

from geometry.manual_validation import Body, validate
from geometry.orientation import orient
from models.kits import incomplete, requirements
from reports.dimensions import dimensioned_figure, mm
from reports.labels import legend
from reports.layers import layer_signature, scheme_code
from reports.layout import Document, Sheet
from reports.projections import TopView
from visualization.pallet_scene import mixed_color


def installation(data, project):
    """Strict check for callers requiring the configured support threshold."""
    _validate(data, project, project.optimization.minimum_support_percent)
    return data


def support_issue(data, project):
    """Production documents may flag positive contact, never a floating bundle."""
    report = _validate(data, project, 0)
    if report.minimum and report.minimum[0] + 1e-7 < project.optimization.minimum_support_percent:
        return report.minimum


def support_warning(issue, threshold):
    percent, z = issue
    return (f"Недостаточная опора {percent:.2f} % при требуемых {threshold:g} % "
            f"на высоте {z:g} мм. Требуется согласование.")


def _validate(data, project, threshold):
    """Earlier bottoms are at or below the target. An earlier prism blocking
    descent would therefore also intersect the final volume at the target.
    Checking final collisions suffices for vertical insertion without rotation.
    """
    length, width, base = data.base_mm
    gap = data.overhang_limit_mm
    gap_y = gap if data.width_overhang_mm is None else data.width_overhang_mm
    deck = box(0, 0, length, width)
    if min(length+2*gap, width+2*gap_y) <= 0 or not data.positions:
        raise ValueError("Нет места для укладки.")
    parts = {p.item: p for p in data.parts}
    bodies, shapes = [], {}
    reduced = Counter()
    levels = Counter()
    for pos in data.positions:
        part = parts[pos.item]
        bundle = project.order[pos.item].bundle
        if pos.flipped and (bundle.mode == "rectangular" or not bundle.mirror_enabled):
            raise ValueError(f"Запрещён переворот позиции {pos.item+1}.")
        key = pos.item, pos.angle, pos.flipped
        if key not in shapes:
            profile = part.profile
            if profile is None:
                if bundle.mode != "rectangular":
                    raise ValueError("Нет контура DXF.")
                profile = box(0, 0, part.length_mm, part.width_mm)
            shapes[key] = orient(profile, pos.angle, pos.flipped)
        material = affinity.translate(shapes[key], pos.x, pos.y)
        if abs(pos.z-base) <= 1e-8 and material.intersection(deck).area <= 1e-8:
            raise ValueError(f"Нет опоры на основание у позиции {pos.item+1}.")
        short = pos.height_mm < part.height_mm
        if short:
            reduced[pos.item] += 1
            if abs(pos.height_mm - part.height_mm * part.short_boxes / part.per_bundle) > 1e-7:
                raise ValueError(f"Неверная высота неполной пачки позиции № {pos.item+1}.")
        bodies.append(Body((pos.z, levels[pos.z]), pos.z+pos.height_mm, material,
                           bundle.mode == "dxf_bounds", short))
        levels[pos.z] += 1

    if reduced != Counter(part.item for part in data.parts if part.short_boxes):
        raise ValueError("Проверьте места неполных пачек. Пересчитайте заказ.")
    report = validate(bodies, box(-gap, -gap_y, length+gap, width+gap_y), base,
                      data.height_limit_mm or project.pallet.max_total_height_mm, threshold)
    if report.errors:
        raise ValueError(report.message())
    return report


def _groups(view, levels):
    """Keep actual step numbers and the cumulative height, including taller neighbours."""
    groups = {}
    heights = {}
    top = view.data.base_mm[2]
    for number, z in enumerate(levels, 1):
        layer = view.layers[z]
        top = max(top, max(z+p.height_mm for p, _ in layer))
        heights[number] = top
        groups.setdefault(layer_signature(layer), []).append(number)
    result = []
    for numbers in groups.values():
        # Long regular alternations still need only one drawing per pattern.
        if len(numbers) > 5:
            stride = numbers[1]-numbers[0]
            if stride > 1 and all(b-a == stride for a, b in zip(numbers, numbers[1:])):
                label = f"{numbers[0]}, {numbers[1]}, {numbers[2]}, …, {numbers[-1]}"
                result.append((numbers, label, heights[numbers[-1]]))
                continue
        # Keep long, irregular sequences readable even on narrow sheets.
        spans = []
        for n in numbers:
            if spans and n == spans[-1][1]+1:
                spans[-1] = (spans[-1][0], n)
            else:
                spans.append((n, n))
        for start in range(0, len(spans), 5):
            batch = spans[start:start+5]
            label = ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in batch)
            steps = [n for a, b in batch for n in range(a, b+1)]
            result.append((steps, label, heights[steps[-1]]))
    return sorted(result, key=lambda group: group[0][0])


def _step_words(count):
    if not 11 <= count % 100 <= 14:
        if count % 10 == 1:
            return "одинаковый слой", "шаг"
        if count % 10 in (2, 3, 4):
            return "одинаковых слоя", "шага"
    return "одинаковых слоёв", "шагов"


def step_documents(data, project, *, copies=1, sheet=Sheet()):
    issue = support_issue(data, project)
    view = TopView(data)
    levels = data.levels
    parts = {p.item: p for p in data.parts}
    kits = incomplete(requirements(project), Counter(p.item for p in data.positions))
    warning = "".join(f" Неполный комплект № {k}." for k in kits)
    colors = {f"{i+1:02d}": QColor(mixed_color(i)).lighter(125) for i in parts}
    docs = []
    pallet = (f"Паллета № {data.number}" if copies == 1
              else f"Паллеты № {data.number}–{data.number+copies-1}")
    groups = _groups(view, levels)
    order = ""
    if any(steps[-1]-steps[0]+1 != len(steps) for steps, _, _ in groups):
        if len(levels) <= 16:
            codes = {n: scheme_code(i) for i, (steps, _, _) in enumerate(groups, 1) for n in steps}
            order = "Снизу вверх   " + " → ".join(codes[n] for n in range(1, len(levels)+1))
        else:
            order = "Укладывайте по номерам шагов снизу вверх."
    for index, (steps, numbers, top) in enumerate(groups, 1):
        z = levels[steps[0]-1]
        layer = view.layers[z]
        counts = Counter((p.item, p.height_mm) for p, _ in layer)
        rows, total, short = [], 0, False
        for (i, height), count in sorted(counts.items()):
            part = parts[i]
            reduced = height < part.height_mm
            short |= reduced
            per = part.short_boxes if reduced else part.per_bundle
            name = part.name + (f" · комплект № {part.kit}" if part.kit else "")
            size = " × ".join(map(mm, (part.length_mm, part.width_mm, height)))
            rows.append((f"{i+1:02d}", name + (" · неполная" if reduced else ""),
                         size, per, count, count*per))
            total += count*per
        count = len(steps)
        label = ("Шаг " if count == 1 else "Шаги ") + numbers
        subtitle = data.project
        if order:
            subtitle += f"\nСхема {scheme_code(index)}   ·   {order}"
        if count > 1:
            layers_word, steps_word = _step_words(count)
            if steps[-1]-steps[0]+1 == count:
                subtitle += f"\nУложите {count} {layers_word} по этой схеме."
            else:
                subtitle += "\nНа каждом из указанных шагов уложите один слой по схеме."
            rows.append(("", "На один слой", "", "", len(layer), total))
            rows.append(("", f"Всего за {count} {steps_word}", "", "", len(layer)*count, total*count))
        else:
            rows.append(("", "Всего на шаге", "", "", len(layer), total))
        if steps[0] > 1:
            subtitle += f"\nСерым показаны пачки, уложенные до шага {steps[0]}."
        footer = f"{date.today():%d.%m.%Y}   ·   Передний край внизу   ·   Размеры в мм\n" + legend(layer)
        if short:
            footer += "\nШтриховка — неполная пачка. Сверху ничего не ставить."
        footer += "\nПроверена геометрия укладки. Прочность и устойчивость требуют отдельной проверки." + warning
        if issue:
            footer += "\nВнимание! " + support_warning(issue, project.optimization.minimum_support_percent)
        doc = Document(f"{label} из {len(levels)}   /   {pallet}", subtitle,
                       [("Поз.", 1), ("Изделие", 3.6), ("Пачка, мм", 3.2), ("Кор./пач.", 1.7),
                        ("Пачек", 1.5), ("Коробок", 1.9)], rows,
                       figure=dimensioned_figure(view, z, step_height=top, step_number=steps[-1]), min_figure=1000,
                       row_colors=colors, aspect=0.95, paper=sheet.paper, orientation=sheet.orientation, footer=footer)
        docs.append((label, doc))
    height = min(doc.pages[0].figure_height for _, doc in docs)
    for _, doc in docs:
        doc.pages[0] = replace(doc.pages[0], figure_height=height)
    return docs
