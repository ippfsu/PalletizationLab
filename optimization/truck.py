"""Floor loading for one type of loaded pallet."""

from dataclasses import dataclass
from math import floor, isfinite

from optimization.search_control import SearchControl, SearchStopped
from optimization.rectangular import RectPlacement, _maxrects, _valid_nonoverlap, _within_overhang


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


def optimize_truck(*, length_mm, width_mm, height_mm, count, pallet: LoadedPallet,
                   control: SearchControl | None = None) -> TruckLayout:
    sizes = (length_mm, width_mm, height_mm, pallet.length_mm, pallet.width_mm, pallet.height_mm)
    if any(not isfinite(value) or value <= 0 for value in sizes):
        raise ValueError("Размеры кузова и загруженной паллеты должны быть положительными.")
    if not isinstance(count, int) or not 1 <= count <= 1000:
        raise ValueError("Укажите от 1 до 1000 паллет.")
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
