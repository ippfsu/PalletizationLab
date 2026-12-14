"""Bottom-up guillotine packing of rectangular bundle envelopes."""
from dataclasses import dataclass
from decimal import Decimal
from heapq import heapify, heappop, heappush
from math import isfinite

from models.kits import requirements, restrict_to_kits
from optimization.search_control import SearchStopped


@dataclass(frozen=True)
class Placement:
    item: int
    x: float
    y: float
    z: float
    rotated: bool


def _join(rectangles, vertical, control):
    """Join disjoint rectangles along a complete shared edge."""
    def oriented():
        for x, y, a, b in rectangles:
            yield (x, a, y, b) if vertical else (y, b, x, a)

    result = []
    for n, (line, span, start, size) in enumerate(sorted(oriented())):
        if n % 256 == 0:
            control.checkpoint()
        if result:
            prev, width, origin, length = result[-1]
            if (prev, width, origin + length) == (line, span, start):
                result[-1] = (line, span, origin, length + size)
                continue
        result.append((line, span, start, size))
    return [(line, start, span, size) if vertical else (start, line, size, span)
            for line, span, start, size in result]


def _surfaces(rectangles, vertical, control):
    # All inputs are disjoint tops at exactly one elevation. Preserve their
    # area in each merged rectangle, so every subrectangle has full support.
    area = sum(a*b for _, _, a, b in rectangles)
    while len(rectangles) > 1:
        count = len(rectangles)
        rectangles = _join(rectangles, vertical, control)
        rectangles = _join(rectangles, not vertical, control)
        if len(rectangles) == count:
            break
    if sum(a*b for _, _, a, b in rectangles) != area:
        raise ValueError("Ошибка расчёта площади опоры")
    return rectangles


def pack(project, *, control):
    p = project.pallet
    dimensions = [p.length_mm, p.width_mm, p.base_height_mm,
                  p.max_total_height_mm, p.max_overhang_mm]
    if not all(isfinite(d) and d >= 0 for d in dimensions):
        raise ValueError("Проверьте размеры паллеты и свес")
    quantities = []
    for row in project.order:
        b = row.bundle
        xyz = b.box_length_mm, b.box_width_mm, b.bundle_height_mm
        if not all(isfinite(d) and d > 0 for d in xyz) or not 1 <= row.quantity <= 1000000:
            raise ValueError(f"Проверьте размеры и количество для {row.name}")
        dimensions.extend(xyz)
        quantities.append(row.quantity)

    # Common integer units keep contact edges exact, including decimal DXF sizes.
    values = [Decimal(str(d)) for d in dimensions]
    scale = 10 ** max(0, -min(d.as_tuple().exponent for d in values))
    length, width, base, limit, margin, *sizes = [int(d * scale) for d in values]
    root = (-margin, -margin, length + 2*margin, width + 2*margin)
    choices = []
    for i in range(len(quantities)):
        a, b, h = sizes[3*i:3*i+3]
        choices.append((i, a, b, h, False))
        if a != b:
            choices.append((i, b, a, h, True))

    groups = requirements(project)
    if groups:
        return _pack_kits(project, groups, root, base, limit, choices, sizes, scale, quantities, control)

    auto = project.auto_quantity
    total = sum(quantities)
    capacity = root[2] * root[3] * (limit-base)
    best = None
    strategies = ("volume", "grid", "height", "original")
    for number, strategy in enumerate(strategies):
        remaining = quantities.copy()
        pallets = []
        left = total
        volume = 0
        try:
            while left:
                current = []
                placements = _fill(root, base, limit, choices, remaining, auto, strategy, control)
                for x, y, z, choice in placements:
                    i, a, b, h, rotated = choice
                    if not current:
                        pallets.append(current)
                    current.append(Placement(i, x/scale, y/scale, z/scale, rotated))
                    volume += a*b*h
                    if not auto:
                        remaining[i] -= 1
                        left -= 1
                    if len(current) == 1 or len(current) % 256 == 0:
                        fraction = 0 if auto else (total-left)/total
                        control.progress(int(100*(number+fraction)/len(strategies)),
                                         f"Вариант {number+1} · паллета {len(pallets)} · пачек {len(current)}")
                    if not left:
                        break
                if auto or not current:
                    break
        except SearchStopped:
            if control.cancelled:
                raise
            return best[1] if best else (pallets, remaining)

        score = (volume,) if auto else (-left, -len(pallets))
        if best is None or score > best[0]:
            best = score, (pallets, remaining)
        # A complete pass leaves only items that cannot fit an empty pallet.
        # Stop once the volume bound rules out any better packing.
        if not pallets or (auto and volume == capacity):
            break
        if not auto and volume > (len(pallets)-1)*capacity:
            break
    return best[1]


def _pack_kits(project, groups, root, base, limit, choices, sizes, scale, quantities, control):
    """Commit a pallet only after a trial has placed every reserved kit member."""
    auto = project.auto_quantity
    remaining = quantities.copy()
    volumes = [a*b*h for a, b, h in zip(sizes[::3], sizes[1::3], sizes[2::3])]
    capacity = root[2]*root[3]*max(0, limit-base)
    loose = [i for i, row in enumerate(project.order) if not row.kit]
    groups = sorted(groups.values(), key=lambda g: sum(volumes[i]*g[i] for i in g), reverse=True)
    total = sum(quantities)
    pallets = []

    def trial(reserved, fill=False):
        for strategy in ("volume", "grid", "height", "original", "area"):
            pending = reserved.copy()
            if fill:
                for i in loose:
                    pending[i] = capacity//volumes[i] if auto else remaining[i]
            current = []
            for x, y, z, choice in _fill(root, base, limit, choices, pending, False,
                                         strategy, control, priority=reserved):
                i, _, _, _, rotated = choice
                current.append(Placement(i, x/scale, y/scale, z/scale, rotated))
                pending[i] -= 1
            if all(not reserved[i] or not count for i, count in enumerate(pending)):
                return current
        return None

    try:
        while True:
            control.checkpoint()
            reserved = [0]*len(quantities)
            space = capacity
            current = []
            for group in groups:
                unit_volume = sum(volumes[i]*unit for i, unit in group.items())
                high = space//unit_volume
                if not auto:
                    high = min(high, *(remaining[i]//unit for i, unit in group.items()))
                low = 0
                # Check the volume bound first. Regular grids often reach it.
                copies = high
                while low < high:
                    control.checkpoint()
                    candidate = reserved.copy()
                    for i, unit in group.items():
                        candidate[i] = copies*unit
                    layout = trial(candidate)
                    if layout is None:
                        high = copies-1
                    else:
                        low = copies
                        current = layout
                    copies = (low+high+1)//2
                for i, unit in group.items():
                    reserved[i] = low*unit
                space -= low*unit_volume
            if space and any(auto or remaining[i] for i in loose):
                current = trial(reserved, fill=True) or current
            if not current:
                break
            pallets.append(current)
            if auto:
                break
            for pos in current:
                remaining[pos.item] -= 1
            if len(pallets) == 1 or len(pallets) % 64 == 0:
                control.progress(100*(total-sum(remaining))//total, f"Паллет с грузом: {len(pallets)}")
            if not any(remaining):
                break
    except SearchStopped:
        if control.cancelled:
            raise
    return pallets, remaining


def _choose(choices, remaining, auto, length, width, height, strategy, reserved=None):
    best = score = None
    for choice in choices:
        i, a, b, h, _ = choice
        if (not auto and not remaining[i]) or a > length or b > width or h > height:
            continue
        count = (length//a) * (width//b)
        volume = a*b*h
        priority = volume
        if strategy == "grid":
            capacity = count * (height//h)
            priority = volume * (capacity if auto else min(capacity, remaining[i]))
        elif strategy == "height":
            priority = h
        elif strategy == "area":
            priority = a*b
        key = bool(reserved and reserved[i]), priority, volume, count, a
        if score is None or key > score:
            best, score = choice, key
    return best


def _fill(root, base, limit, choices, remaining, auto, strategy, control, priority=None):
    levels = [base]
    tops = {base: [root]}
    while levels:
        control.checkpoint()
        z = heappop(levels)
        spaces = tops.pop(z)
        vertical = strategy in ("grid", "height")
        if strategy != "original":
            spaces = _surfaces(spaces, vertical, control)
        heapify(spaces)
        while spaces:
            control.checkpoint()
            x, y, l, w = heappop(spaces)
            choice = _choose(choices, remaining, auto, l, w, limit-z, strategy, priority)
            if choice is None:
                continue
            _, a, b, h, _ = choice
            yield x, y, z, choice
            if l > a:
                heappush(spaces, (x+a, y, l-a, w if vertical else b))
            if w > b:
                heappush(spaces, (x, y+b, a if vertical else l, w-b))
            if z+h < limit:
                if z+h not in tops:
                    heappush(levels, z+h)
                    tops[z+h] = []
                tops[z+h].append((x, y, a, b))


def repeat_layer(project, template, *, control):
    """Repeat each footprint from the deck, stacking at its own bundle height."""
    p = project.pallet
    remaining = [row.quantity for row in project.order]
    heights = [row.bundle.bundle_height_mm for row in project.order]
    if any(not isfinite(h) or h <= 0 for h in heights):
        raise ValueError("Высота пачки должна быть положительной.")
    auto = project.auto_quantity
    pallets = []
    total = sum(remaining)
    placed = 0
    groups = requirements(project)
    capacities = [0]*len(remaining)
    for piece in template:
        capacities[piece.item] += max(1, int((p.max_total_height_mm-p.base_height_mm+1e-8)
                                            / heights[piece.item]))
    while True:
        allowance = capacities.copy() if auto else [min(c, r) for c, r in zip(capacities, remaining)]
        restrict_to_kits(groups, allowance)
        active = list(template)
        current = []
        level = 0
        while active:
            following = []
            for piece in active:
                control.checkpoint()
                i = piece.item
                if allowance[i] <= 0:
                    continue
                h = heights[i]
                z = p.base_height_mm + level*h
                # Preserve a manually placed first layer even when it is too tall.
                if level and z+h > p.max_total_height_mm + 1e-8:
                    continue
                current.append(Placement(i, piece.x_mm, piece.y_mm, round(z, 9), piece.rotated))
                if not auto:
                    remaining[i] -= 1
                allowance[i] -= 1
                following.append(piece)
                placed += 1
                if placed % 256 == 0:
                    control.progress(0 if auto else placed*100//total, f"Размещено пачек: {placed}")
            active = following
            level += 1
        if not current:
            break
        pallets.append(current)
        if auto:
            break
    return pallets, remaining
