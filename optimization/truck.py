"""Floor loading for uniform pallets and mixed orders."""

from dataclasses import dataclass, replace
from math import floor, isfinite

from optimization.search_control import SearchControl, SearchStopped
from optimization.rectangular import RectPlacement, _maxrects, _split_free, _valid_nonoverlap, _within_overhang


@dataclass(frozen=True)
class LoadedPallet:
    length_mm: float
    width_mm: float
    height_mm: float
    boxes: int


@dataclass(frozen=True)
class TruckLayout:
    placements: tuple[RectPlacement, ...]
    remaining: int
    boxes: int
    area_mm2: float
    fill_percent: float
    notice: str = ""
    numbers: tuple[int, ...] = ()


def _fit(span, edge):
    return floor((span + 1e-8) / edge)


def _mixed_rows(length, width, pallet, limit, *, transpose):
    if transpose:
        length, width = width, length
    a, b = pallet.length_mm, pallet.width_mm
    along_a, along_b = min(limit, _fit(length, a)), min(limit, _fit(length, b))
    best = (0, 0)
    count = 0
    for rows_a in range(min(limit, _fit(width, b)) + 1 if along_a else 1):
        rows_b = min(limit, _fit(max(0, width - rows_a * b), a)) if along_b else 0
        capacity = rows_a * along_a + rows_b * along_b
        if capacity > count:
            best, count = (rows_a, rows_b), capacity
        if count >= limit:
            break

    placements = []
    y = 0.0
    for rows, line, dx, dy, rotated in (
        (best[0], along_a, a, b, False),
        (best[1], along_b, b, a, True),
    ):
        for _ in range(rows):
            for col in range(min(line, limit - len(placements))):
                x = col * dx
                if transpose:
                    placements.append(RectPlacement(y, x, dy, dx, not rotated))
                else:
                    placements.append(RectPlacement(x, y, dx, dy, rotated))
            if len(placements) == limit:
                return placements
            y += dy
    return placements


def check_gap(gap):
    if not isfinite(gap) or gap < 0:
        raise ValueError("Расстояние между паллетами должно быть неотрицательным.")


def _padded(load, gap):
    return replace(load, length_mm=load.length_mm + gap, width_mm=load.width_mm + gap)


def _physical(layout, loads, length, width):
    """Remove virtual strips. Use source sizes to avoid rounding actual dimensions."""
    placements = []
    for i, rect in enumerate(layout.placements):
        load = loads[layout.numbers[i]-1 if layout.numbers else 0]
        a, b = load.length_mm, load.width_mm
        if rect.rotated:
            a, b = b, a
        placements.append(replace(rect, length_mm=a, width_mm=b))
    area = sum(r.length_mm * r.width_mm for r in placements)
    return replace(layout, placements=tuple(placements), area_mm2=area,
                   fill_percent=min(100, 100 * area / (length * width)))


def optimize_truck(*, length_mm, width_mm, height_mm, count, pallet: LoadedPallet,
                   control: SearchControl | None = None, order_count=False, gap_mm=0.0) -> TruckLayout:
    sizes = (length_mm, width_mm, height_mm, pallet.length_mm, pallet.width_mm, pallet.height_mm)
    if any(not isfinite(value) or value <= 0 for value in sizes):
        raise ValueError("Размеры кузова и загруженной паллеты должны быть положительными.")
    if not isinstance(count, int) or (count < 1 or (not order_count and count > 1000)):
        raise ValueError("Укажите от 1 до 1000 паллет.")
    check_gap(gap_mm)
    if gap_mm:
        # Extend the floor too, so no clearance is charged at the walls.
        layout = optimize_truck(length_mm=length_mm + gap_mm, width_mm=width_mm + gap_mm,
                                height_mm=height_mm, count=count, pallet=_padded(pallet, gap_mm),
                                control=control, order_count=order_count)
        return _physical(layout, (pallet,), length_mm, width_mm)
    if pallet.height_mm > height_mm + 1e-8:
        return TruckLayout((), count, 0, 0.0, 0.0, "Загруженная паллета выше кузова.")

    control = control or SearchControl()

    def valid(items):
        return _within_overhang(items, length_mm, width_mm, 0) and _valid_nonoverlap(
            items, checkpoint=control.checkpoint)

    best = []
    pallet_area = pallet.length_mm * pallet.width_mm
    floor_area = length_mm * width_mm
    upper_bound = min(count, floor(floor_area / pallet_area + 1e-9))
    try:
        for index, transpose in enumerate((False, True)):
            if len(best) >= upper_bound:
                break
            control.progress(index * 20, "Проверка рядовых схем кузова")
            rows = _mixed_rows(length_mm, width_mm, pallet, count, transpose=transpose)
            if len(rows) > len(best) and valid(rows):
                best = rows
        for strategy in range(3):
            if len(best) >= upper_bound:
                break
            control.progress(40 + strategy * 20, "Поиск смешанной раскладки кузова")
            packed = _maxrects(length_mm, width_mm, pallet.length_mm, pallet.width_mm,
                               0, 0, strategy, max_items=count, checkpoint=control.checkpoint)
            if len(packed) > len(best) and valid(packed):
                best = packed
    except SearchStopped:
        pass

    area = len(best) * pallet_area
    notice = "" if best or control.stop_reason else "Паллета не помещается на полу кузова ни в одной ориентации."
    return TruckLayout(tuple(best), count - len(best), len(best) * pallet.boxes,
                       area, min(100.0, 100 * area / floor_area), notice)


def mixed_load(project, placements, *, control, prior_counts=None):
    """Envelope includes the deck and the actual overhang on each side."""
    p = project.pallet
    left = front = 0
    right, back, top = p.length_mm, p.width_mm, p.base_height_mm
    counts = {}
    for n, pos in enumerate(placements):
        if n % 256 == 0:
            control.checkpoint()
        b = project.order[pos.item].bundle
        a, c = b.box_length_mm, b.box_width_mm
        if pos.rotated:
            a, c = c, a
        left, front = min(left, pos.x), min(front, pos.y)
        right, back = max(right, pos.x+a), max(back, pos.y+c)
        top = max(top, pos.z+b.height_for(pos.short_boxes))
        counts[pos.item] = counts.get(pos.item, 0) + 1
    boxes = 0
    for i, count in counts.items():
        previous = prior_counts.get(i, 0) if prior_counts else 0
        row = project.order[i]
        boxes += row.boxes_for(previous + count, project.auto_quantity) - row.boxes_for(previous, project.auto_quantity)
    return LoadedPallet(right-left, back-front, top, boxes)


def optimize_order_truck(*, length_mm, width_mm, height_mm, loads, control, gap_mm=0.0):
    """Load actual order pallets, including partly filled ones, at most once."""
    if any(not isfinite(d) or d <= 0 for d in (length_mm, width_mm, height_mm)):
        raise ValueError("Размеры кузова должны быть положительными.")
    check_gap(gap_mm)
    if gap_mm:
        loads = tuple(loads)
        layout = optimize_order_truck(length_mm=length_mm + gap_mm, width_mm=width_mm + gap_mm,
                                      height_mm=height_mm, loads=[_padded(p, gap_mm) for p in loads],
                                      control=control)
        return _physical(layout, loads, length_mm, width_mm)
    eligible = []
    for number, load in enumerate(loads, 1):
        control.checkpoint()
        if load.height_mm <= height_mm + 1e-8:
            eligible.append((number, load))
    excluded = len(loads)-len(eligible)
    notice = f"Выше кузова: {excluded}." if excluded else ""
    if not eligible:
        return TruckLayout((), len(loads), 0, 0, 0, notice)

    best = []
    first = eligible[0][1]
    if all((p.length_mm, p.width_mm) == (first.length_mm, first.width_mm) for _, p in eligible):
        capacity = _fit(length_mm*width_mm, first.length_mm*first.width_mm)
        count = min(len(eligible), max(1, capacity))
        result = optimize_truck(length_mm=length_mm, width_mm=width_mm, height_mm=height_mm,
                                count=count, pallet=first, control=control, order_count=True)
        best = list(zip(result.placements, eligible))
    else:
        # Try both small and large footprints first, keeping the best complete pass.
        try:
            best_score = (0, 0, 0)
            for rows, reverse in ((False, False), (False, True), (True, False), (True, True)):
                extent = boxes = 0
                free = [(0, 0, length_mm, width_mm)]
                plan = []
                for entry in sorted(eligible, key=lambda e: e[1].length_mm*e[1].width_mm,
                                    reverse=reverse):
                    control.checkpoint()
                    if not free:
                        break
                    load = entry[1]
                    a, b = load.length_mm, load.width_mm
                    options = []
                    for x, y, w, h in free:
                        for dx, dy, rotated in ((a, b, False), (b, a, True)):
                            if dx > w + 1e-9 or dy > h + 1e-9:
                                continue
                            # Prefer full transverse rows starting at the cab.
                            if rows:
                                key = (x, y, -_fit(h, dy) * dy, dx)
                            else:
                                key = (min(w-dx, h-dy), max(w-dx, h-dy), y, x)
                            options.append((key, y, x, dx, dy, rotated))
                    if not options:
                        continue
                    _, y, x, dx, dy, rotated = min(options)
                    rect = RectPlacement(x, y, dx, dy, rotated)
                    plan.append((rect, entry))
                    extent = max(extent, rect.right)
                    boxes += load.boxes
                    score = (len(plan), boxes, -extent)
                    if score > best_score:
                        best_score = score
                        best = plan
                    free = _split_free(free, rect, control.checkpoint)
        except SearchStopped:
            if control.cancelled:
                raise
    if not best and not control.stop_reason:
        notice += " Паллета не помещается на полу кузова."
    area = sum(r.length_mm*r.width_mm for r, _ in best)
    return TruckLayout(tuple(r for r, _ in best), len(loads)-len(best),
                       sum(p.boxes for _, (_, p) in best), area,
                       min(100, 100*area/(length_mm*width_mm)), notice,
                       tuple(n for _, (n, _) in best))
