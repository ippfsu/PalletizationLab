"""Deterministic rectangular bundle packing for a single pallet.

Every placement is checked against the exact user-configured overhang envelope.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, field, fields, replace
from math import floor
from typing import Literal

from geometry.pallet_bounds import working_size
from optimization.search_control import SearchControl, SearchStopped, continue_search


@dataclass(frozen=True)
class RectPlacement:
    x_mm: float
    y_mm: float
    length_mm: float
    width_mm: float
    rotated: bool
    half_turned: bool = False
    flipped: bool = False

    @property
    def right(self) -> float:
        return self.x_mm + self.length_mm

    @property
    def top(self) -> float:
        return self.y_mm + self.width_mm


@dataclass
class RectPackingVariant:
    name: str
    placements: list[RectPlacement]
    pallet_length_mm: float
    pallet_width_mm: float
    bundle_length_mm: float
    bundle_width_mm: float
    bundle_height_mm: float
    boxes_per_bundle: int
    layers: int
    base_height_mm: float
    total_height_mm: float
    fill_percent: float
    overhang_left_mm: float
    overhang_right_mm: float
    overhang_front_mm: float
    overhang_back_mm: float
    max_overhang_mm: float
    overhang_area_mm2: float
    complexity: int
    objective: str
    layer_placements: list[list[RectPlacement]] = field(default_factory=list)
    minimum_support_percent: float = 100.0
    alternating_used: bool = False
    polygonal: bool = False
    pallet_support_percent: float | None = None
    stack_note: str = ""

    @property
    def bundles_per_layer(self) -> int:
        return len(self.layer_placements[0]) if self.layer_placements else len(self.placements)

    @property
    def total_bundles(self) -> int:
        if self.layer_placements:
            return sum(len(layer) for layer in self.layer_placements)
        return self.bundles_per_layer * self.layers

    @property
    def total_boxes(self) -> int:
        return self.total_bundles * self.boxes_per_bundle

    def to_dict(self, *, compact=False) -> dict:
        result = {f.name: getattr(self, f.name) for f in fields(self)
                  if f.name not in ("placements", "layer_placements")}
        result["placements"] = [asdict(p) for p in self.placements]
        layers = self.layer_placements
        cycle = 2 if len(layers) > 1 and layers[0] is not layers[1] else 1
        if compact and layers and all(layer is layers[i % cycle] for i, layer in enumerate(layers)):
            result["layer_cycle"] = [[asdict(p) for p in layer] for layer in layers[:cycle]]
        else:
            result["layer_placements"] = [[asdict(p) for p in layer] for layer in layers]
        result["bundles_per_layer"] = self.bundles_per_layer
        result["total_bundles"] = self.total_bundles
        result["total_boxes"] = self.total_boxes
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "RectPackingVariant":
        values = {f.name: data[f.name] for f in fields(cls) if f.name in data}
        values["placements"] = [RectPlacement(**item) for item in data["placements"]]
        values["layer_placements"] = [
            [RectPlacement(**item) for item in layer]
            for layer in data.get("layer_placements", [])
        ]
        if "layer_cycle" in data and not values["layer_placements"]:
            cycle = [[RectPlacement(**item) for item in layer] for layer in data["layer_cycle"]]
            if not 1 <= len(cycle) <= min(2, values["layers"]) or any(not layer for layer in cycle):
                raise ValueError("Некорректный цикл слоёв.")
            values["layer_placements"] = [cycle[i % len(cycle)] for i in range(values["layers"])]
        variant = cls(**values)
        if not variant.placements or variant.layers < 1:
            raise ValueError("Пустая схема укладки.")
        if variant.layer_placements and (
            len(variant.layer_placements) != variant.layers
            or any(not layer for layer in variant.layer_placements)
        ):
            raise ValueError("Некорректное расписание слоёв.")
        return variant

    def envelope(self):
        layers = self.layer_placements or [self.placements]
        distinct = {id(layer): layer for layer in layers}.values()
        min_x = min(p.x_mm for layer in distinct for p in layer)
        min_y = min(p.y_mm for layer in distinct for p in layer)
        max_x = max(p.right for layer in distinct for p in layer)
        max_y = max(p.top for layer in distinct for p in layer)
        return min_x, min_y, max_x, max_y

    @property
    def footprint_area(self):
        x, y, right, back = self.envelope()
        return round((right-x)*(back-y), 6)

    def display_offset(self) -> tuple[float, float]:
        min_x, min_y, max_x, max_y = self.envelope()
        return ((self.pallet_length_mm - min_x - max_x) / 2,
                (self.pallet_width_mm - min_y - max_y) / 2)

    def display_metrics(self) -> "RectPackingVariant":
        if self.polygonal:  # Already measured on centred material profiles.
            return self
        dx, dy = self.display_offset()
        layers = self.layer_placements or [self.placements]
        distinct = {id(layer): layer for layer in layers}
        totals = []
        for layer in distinct.values():
            shifted = [replace(p, x_mm=p.x_mm + dx, y_mm=p.y_mm + dy) for p in layer]
            totals.append(_metrics(
                shifted, self.pallet_length_mm, self.pallet_width_mm, self.bundle_length_mm,
                self.bundle_width_mm, self.bundle_height_mm, self.boxes_per_bundle, self.layers,
                self.base_height_mm, self.objective, self.name,
            ))
        names = ("overhang_left_mm", "overhang_right_mm", "overhang_front_mm",
                 "overhang_back_mm", "max_overhang_mm", "overhang_area_mm2")
        return replace(self, fill_percent=min(v.fill_percent for v in totals),
                       **{name: max(getattr(v, name) for v in totals) for name in names})


def _intersect_area(a: RectPlacement, x0: float, y0: float, x1: float, y1: float) -> float:
    return max(0.0, min(a.right, x1) - max(a.x_mm, x0)) * max(0.0, min(a.top, y1) - max(a.y_mm, y0))


def _metrics(placements: list[RectPlacement], pl: float, pw: float, bl: float, bw: float,
             bh: float, boxes: int, layers: int, base: float, objective: str, name: str) -> RectPackingVariant:
    min_x = min((p.x_mm for p in placements), default=0.0)
    max_x = max((p.right for p in placements), default=0.0)
    min_y = min((p.y_mm for p in placements), default=0.0)
    max_y = max((p.top for p in placements), default=0.0)
    left, right = max(0.0, -min_x), max(0.0, max_x - pl)
    front, back = max(0.0, -min_y), max(0.0, max_y - pw)
    pallet_area = pl * pw
    inside = sum(_intersect_area(p, 0, 0, pl, pw) for p in placements)
    total_area = sum(p.length_mm * p.width_mm for p in placements)
    outside = max(0.0, total_area - inside)
    row_levels = sorted({round(p.y_mm, 2) for p in placements})
    complexity = len(row_levels) + sum(1 for p in placements if p.length_mm < p.width_mm)
    return RectPackingVariant(
        name=name, placements=placements, pallet_length_mm=pl, pallet_width_mm=pw,
        bundle_length_mm=bl, bundle_width_mm=bw, bundle_height_mm=bh,
        boxes_per_bundle=boxes, layers=layers, base_height_mm=base,
        total_height_mm=base + layers * bh,
        fill_percent=(inside / pallet_area * 100.0) if pallet_area else 0.0,
        overhang_left_mm=left, overhang_right_mm=right,
        overhang_front_mm=front, overhang_back_mm=back,
        max_overhang_mm=max(left, right, front, back), overhang_area_mm2=outside,
        complexity=complexity, objective=objective,
    )


def _maxrects(pl: float, pw: float, bl: float, bw: float,
              overhang_x: float, overhang_y: float, variant: int,
              max_items: int = 10000, *, checkpoint=continue_search) -> list[RectPlacement]:
    """MaxRects placement inside pallet bounds expanded by exactly the allowed overhang."""
    min_x, min_y = -overhang_x, -overhang_y
    env_w, env_h = pl + 2 * overhang_x, pw + 2 * overhang_y
    free = [(min_x, min_y, env_w, env_h)]
    placed: list[RectPlacement] = []
    while free and len(placed) < max_items:
        checkpoint()
        best = None
        for fi, (fx, fy, fw, fh) in enumerate(free):
            for rotated in (False, True):
                if rotated and abs(bl - bw) < 1e-9:
                    continue
                w, h = (bw, bl) if rotated else (bl, bw)
                if w > fw + 1e-9 or h > fh + 1e-9:
                    continue
                dw, dh = fw - w, fh - h
                short, long = min(dw, dh), max(dw, dh)
                if variant == 0:
                    score = (short, long, fy, fx, int(rotated))
                elif variant == 1:
                    score = (long, short, fx, fy, int(not rotated))
                else:
                    score = (fy, short, fx, long, int(rotated))
                candidate = (score, fi, fx, fy, w, h, rotated)
                if best is None or candidate[0] < best[0]:
                    best = candidate
        if best is None:
            break
        _, _, x, y, w, h, rotated = best
        p = RectPlacement(x, y, w, h, rotated)
        placed.append(p)
        free = _split_free(free, p, checkpoint)
    return placed


def _split_free(free, p, checkpoint):
    """Subtract a placed rectangle and prune contained free rectangles."""
    new_free = []
    for rx, ry, rw, rh in free:
        if p.right <= rx or p.x_mm >= rx + rw or p.top <= ry or p.y_mm >= ry + rh:
            new_free.append((rx, ry, rw, rh))
            continue
        if p.x_mm > rx:
            new_free.append((rx, ry, p.x_mm - rx, rh))
        if p.right < rx + rw:
            new_free.append((p.right, ry, rx + rw - p.right, rh))
        if p.y_mm > ry:
            new_free.append((rx, ry, rw, p.y_mm - ry))
        if p.top < ry + rh:
            new_free.append((rx, p.top, rw, ry + rh - p.top))
    cleaned = []
    for r in new_free:
        checkpoint()
        if r[2] <= 1e-8 or r[3] <= 1e-8:
            continue
        if any(r != q and r[0] >= q[0] - 1e-8 and r[1] >= q[1] - 1e-8
               and r[0] + r[2] <= q[0] + q[2] + 1e-8
               and r[1] + r[3] <= q[1] + q[3] + 1e-8 for q in new_free):
            continue
        if r not in cleaned:
            cleaned.append(r)
    return cleaned


def _row_pattern(pl: float, pw: float, item_x: float, item_y: float,
                 overhang_x: float, overhang_y: float, stagger: bool,
                 rotated: bool = False, *, checkpoint=continue_search) -> list[RectPlacement]:
    """Build a regular grid for one fixed item orientation.

    Both 0° and 90° grids are essential: the best rectangular pallet layout is
    often a simple grid in the orientation opposite to the input's long side.
    """
    result: list[RectPlacement] = []
    y = -overhang_y
    row = 0
    while y + item_y <= pw + overhang_y + 1e-8:
        checkpoint()
        offset = (item_x / 2.0) if stagger and row % 2 else 0.0
        x = -overhang_x + offset
        while x + item_x <= pl + overhang_x + 1e-8:
            result.append(RectPlacement(x, y, item_x, item_y, rotated))
            x += item_x
        y += item_y
        row += 1
    return result


def _valid_nonoverlap(items: list[RectPlacement], *, checkpoint=continue_search) -> bool:
    ordered = sorted(items, key=lambda p: p.x_mm)
    active: list[RectPlacement] = []
    for p in ordered:
        checkpoint()
        active = [q for q in active if q.right > p.x_mm + 1e-8]
        for q in active:
            if (min(p.right, q.right) - max(p.x_mm, q.x_mm) > 1e-8
                    and min(p.top, q.top) - max(p.y_mm, q.y_mm) > 1e-8):
                return False
        active.append(p)
    return True


def _within_overhang(items: list[RectPlacement], pl: float, pw: float, allowed: float, allowed_y=None) -> bool:
    if allowed_y is None:
        allowed_y = allowed
    eps = 1e-7
    return all(p.x_mm >= -allowed - eps and p.y_mm >= -allowed_y - eps
               and p.right <= pl + allowed + eps and p.top <= pw + allowed_y + eps
               for p in items)


def _union_intersection_area(target: RectPlacement, supports: list[RectPlacement]) -> float:
    """Exact area of target covered by the union of lower-layer rectangles."""
    clipped = []
    xs = {target.x_mm, target.right}
    for r in supports:
        x0, x1 = max(target.x_mm, r.x_mm), min(target.right, r.right)
        y0, y1 = max(target.y_mm, r.y_mm), min(target.top, r.top)
        if x1 > x0 + 1e-9 and y1 > y0 + 1e-9:
            clipped.append((x0, x1, y0, y1))
            xs.update((x0, x1))
    area = 0.0
    ordered_x = sorted(xs)
    for xa, xb in zip(ordered_x, ordered_x[1:]):
        if xb <= xa:
            continue
        mid = (xa + xb) / 2.0
        intervals = sorted((y0, y1) for x0, x1, y0, y1 in clipped
                           if x0 < mid < x1)
        covered_y = 0.0
        if intervals:
            start, end = intervals[0]
            for lo, hi in intervals[1:]:
                if lo <= end + 1e-9:
                    end = max(end, hi)
                else:
                    covered_y += end - start
                    start, end = lo, hi
            covered_y += end - start
        area += (xb - xa) * covered_y
    return min(target.length_mm * target.width_mm, area)


def _minimum_support_percent(upper: list[RectPlacement], lower: list[RectPlacement],
                             *, checkpoint=continue_search) -> float:
    if not upper:
        return 100.0
    lower_rectangles = {(p.x_mm, p.y_mm, p.length_mm, p.width_mm) for p in lower}
    values = []
    for item in upper:
        checkpoint()
        if (item.x_mm, item.y_mm, item.length_mm, item.width_mm) in lower_rectangles:
            values.append(100.0)
            continue
        area = item.length_mm * item.width_mm
        covered = _union_intersection_area(item, lower)
        values.append(100.0 * covered / area if area else 0.0)
    return min(values, default=100.0)


def _layout_signature(items: list[RectPlacement]) -> frozenset[tuple[float, float, float, float]]:
    return frozenset((round(p.x_mm, 3), round(p.y_mm, 3),
                      round(p.length_mm, 3), round(p.width_mm, 3)) for p in items)


def _make_layer_schedule(base: list[RectPlacement], alternatives: list[list[RectPlacement]],
                         layers: int, alternate_layers: bool, support_limit: float,
                         *, checkpoint=continue_search):
    """Choose a cyclic A/B schedule only when every upper bundle meets support limit."""
    if not base:
        return [], 100.0, False
    best_pair = None
    if alternate_layers and layers > 1:
        for candidate in alternatives:
            if len(base) != len(candidate) or _layout_signature(base) == _layout_signature(candidate):
                continue
            ab = _minimum_support_percent(candidate, base, checkpoint=checkpoint)
            ba = _minimum_support_percent(base, candidate, checkpoint=checkpoint)
            score = min(ab, ba)
            if score + 1e-7 >= support_limit and (best_pair is None or score > best_pair[0]):
                best_pair = (score, candidate)
    if best_pair is not None:
        score, other = best_pair
        return [base if i % 2 == 0 else other for i in range(layers)], score, True
    return [base for _ in range(layers)], 100.0, False


def _half_turn_layer(items: list[RectPlacement]) -> list[RectPlacement]:
    # Reflect both axes about the layer's bounding-box centre (a rotation by 180°).
    x_sum = min(p.x_mm for p in items) + max(p.right for p in items)
    y_sum = min(p.y_mm for p in items) + max(p.top for p in items)
    return [
        RectPlacement(x_sum - p.right, y_sum - p.top, p.length_mm, p.width_mm,
                      p.rotated, not p.half_turned, p.flipped)
        for p in items
    ]


def optimize_rectangular(*, pallet_length_mm: float, pallet_width_mm: float,
                         base_height_mm: float, max_total_height_mm: float,
                         bundle_length_mm: float, bundle_width_mm: float,
                         bundle_height_mm: float, boxes_per_bundle: int,
                         max_overhang_mm: float = 0.0, width_overhang_mm: float | None = None,
                         objective: Literal["max_density", "max_boxes"] = "max_boxes",
                         max_variants: int = 3, alternate_layers: bool = True,
                         minimum_support_percent: float = 95.0,
                         layer_mode="auto", allow_capacity_loss=False, material=None,
                         control: SearchControl | None = None) -> list[RectPackingVariant]:
    """Return distinct deterministic layouts; each edge overhang is bounded in millimetres."""
    vals = [pallet_length_mm, pallet_width_mm, max_total_height_mm,
            bundle_length_mm, bundle_width_mm, bundle_height_mm]
    if any(v <= 0 for v in vals) or base_height_mm < 0 or boxes_per_bundle < 1:
        raise ValueError("Все размеры должны быть положительными, высота основания — неотрицательной, количество коробок — не менее 1.")
    overhang_y = max_overhang_mm if width_overhang_mm is None else width_overhang_mm
    work_length, work_width = working_size(pallet_length_mm, pallet_width_mm, max_overhang_mm, overhang_y)
    if not 0 <= minimum_support_percent <= 100:
        raise ValueError("Минимальная опора должна находиться в диапазоне от 0 до 100 %." )
    if max_total_height_mm <= base_height_mm:
        raise ValueError("Максимальная общая высота должна превышать высоту основания паллеты.")
    layers = floor((max_total_height_mm - base_height_mm + 1e-9) / bundle_height_mm)
    if layers < 1:
        raise ValueError("Пачка не помещается по высоте: проверьте высоту пачки и ограничение паллеты.")

    # Canonicalize the bundle sides. Swapping the entered length and width describes
    # the same physical rectangle and must not change the generated layout.
    swapped_input = bundle_length_mm < bundle_width_mm
    bl, bw = max(bundle_length_mm, bundle_width_mm), min(bundle_length_mm, bundle_width_mm)
    envelope_area = work_length * work_width
    estimated_candidates = envelope_area / (bl * bw)
    if estimated_candidates > 25000:
        raise ValueError("Слишком мелкие пачки относительно паллеты: расчёт потребовал бы более 25 000 размещений на слой. Проверьте размеры пачки и единицы измерения.")

    control = control or SearchControl()
    checkpoint = control.checkpoint
    pl, pw = pallet_length_mm, pallet_width_mm
    overhang = max_overhang_mm
    generators = [
        (_maxrects, (pl, pw, bl, bw, overhang, overhang_y, strategy))
        for strategy in range(3)
    ] + [
        (_row_pattern, (pl, pw, sx, sy, overhang, overhang_y, stagger, rotated))
        for sx, sy, rotated in ((bl, bw, False), (bw, bl, True))
        for stagger in (False, True)
    ]

    candidates = {}
    try:
        # Establish a grid result first. Keep the original generator priorities
        # for tie-breaking and for selecting which equal layouts to retain.
        for completed, index in enumerate((3, 5, 4, 6, 0, 1, 2)):
            control.progress(completed * 65 // len(generators), "Поиск схем слоя")
            generate, args = generators[index]
            items = generate(*args, checkpoint=checkpoint)
            if not items or not _within_overhang(items, pl, pw, overhang, overhang_y):
                continue
            signature = _layout_signature(items)
            previous = candidates.get(signature)
            if previous is not None and previous[0] < index:
                continue
            if generate is _maxrects and not _valid_nonoverlap(items, checkpoint=checkpoint):
                continue
            if swapped_input:
                items = [replace(p, rotated=not p.rotated) for p in items]
            variant = _metrics(items, pl, pw, bundle_length_mm, bundle_width_mm,
                               bundle_height_mm, boxes_per_bundle, layers, base_height_mm, objective, "")
            variant.layer_placements = [items] * layers
            candidates[signature] = index, variant
    except SearchStopped:
        pass

    variants = [variant for _, variant in sorted(candidates.values(), key=lambda entry: entry[0])]
    alternate_layers = layer_mode == "bond" or (layer_mode == "auto" and alternate_layers)
    rank_bonds = alternate_layers and (layer_mode == "bond" or allow_capacity_loss or material is not None)
    if not control.stop_reason and alternate_layers and layers > 1 and not rank_bonds:
        try:
            for index, variant in enumerate(variants):
                control.progress(65 + index * 35 // len(variants), "Проверка опоры слоёв")
                items = variant.placements
                schedule, support, alternating_used = _make_layer_schedule(
                    items, [other.placements for other in variants if other is not variant],
                    layers, True, minimum_support_percent, checkpoint=checkpoint,
                )
                if not alternating_used:
                    turned = _half_turn_layer(items)
                    if _within_overhang(turned, pl, pw, overhang, overhang_y):
                        turned_support = min(
                            _minimum_support_percent(turned, items, checkpoint=checkpoint),
                            _minimum_support_percent(items, turned, checkpoint=checkpoint),
                        )
                        if turned_support + 1e-7 >= max(50., minimum_support_percent):
                            schedule = [turned if layer % 2 else items for layer in range(layers)]
                            support, alternating_used = turned_support, True
                variant.layer_placements = schedule
                variant.minimum_support_percent = support
                variant.alternating_used = alternating_used
        except SearchStopped:
            pass

    bundle_area = bl * bw
    pallet_area = pallet_length_mm * pallet_width_mm
    if objective == "max_density":
        variants.sort(key=lambda v: (-(v.fill_percent - 150.0 * v.overhang_area_mm2 / pallet_area),
                                     -v.total_bundles, v.footprint_area, v.max_overhang_mm, v.complexity))
    elif not alternate_layers:
        # The truck must accommodate both the deck and the centred load.
        def stack_key(variant):
            x, y, right, back = variant.envelope()
            length = max(pl, right - x)
            width = max(pw, back - y)
            overhang = max(length - pl, width - pw) / 2
            return (-variant.total_boxes, round(length * width, 6), overhang,
                    variant.footprint_area, variant.complexity)

        variants.sort(key=stack_key)
    else:
        variants.sort(key=lambda v: (-(v.total_bundles - 1.5 * v.overhang_area_mm2 * v.layers / bundle_area),
                                     -v.total_boxes, -v.fill_percent, v.footprint_area, v.max_overhang_mm, v.complexity))
    if rank_bonds:
        from optimization.bonding import rank_layers
        variants = rank_layers(variants, material, minimum_support_percent, allow_capacity_loss, control)
    variants = variants[:max_variants]
    for i, variant in enumerate(variants, 1):
        variant.name = f"Вариант {i}"
    return variants
