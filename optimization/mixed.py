"""Bottom-up guillotine packing of rectangular bundle envelopes."""
from dataclasses import dataclass
from decimal import Decimal
from heapq import heapify, heappop, heappush
from math import isfinite

from models.kits import requirements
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


def pack(project, *, control, template=()):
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
    coords = [Decimal(str(v)) for piece in template for v in (piece.x_mm, piece.y_mm)]
    scale = 10 ** max(0, -min(d.as_tuple().exponent for d in values + coords))
    length, width, base, limit, margin, *sizes = [int(d * scale) for d in values]
    root = (-margin, -margin, length + 2*margin, width + 2*margin)
    choices = []
    for i in range(len(quantities)):
        a, b, h = sizes[3*i:3*i+3]
        choices.append((i, a, b, h, False))
        if a != b:
            choices.append((i, b, a, h, True))

    groups = requirements(project)
    if groups or template:
        return _pack_kits(project, groups, root, base, limit, choices, sizes, scale,
                          quantities, control, template)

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


def _pack_kits(project, groups, root, base, limit, choices, sizes, scale, quantities, control, template):
    """Commit a pallet only after a trial has placed every reserved kit member."""
    auto = project.auto_quantity
    remaining = quantities.copy()
    volumes = [a*b*h for a, b, h in zip(sizes[::3], sizes[1::3], sizes[2::3])]
    capacity = root[2]*root[3]*max(0, limit-base)
    loose = [i for i, row in enumerate(project.order) if not row.kit]
    manual = {piece.item for piece in template}
    manual_loose = manual.intersection(loose)
    stack_capacity = [0]*len(quantities)
    for piece in template:
        stack_capacity[piece.item] += max(1, (limit-base)//sizes[3*piece.item+2])
    automatic = [choice for choice in choices if choice[0] not in manual]
    groups = sorted(groups.values(), key=lambda g: sum(volumes[i]*(g[i] or 1) for i in g), reverse=True)
    total = sum(quantities)
    pallets = []

    def trial(reserved, extras=()):
        best = None
        best_volume = -1
        for strategy in ("volume", "grid", "height", "original", "area"):
            pending = reserved.copy()
            needed = reserved.copy()
            for i in extras:
                pending[i] = max(reserved[i], capacity//volumes[i]) if auto else remaining[i]
            # Leave room for required automatic members above manual stacks.
            spare = max(0, capacity - sum(n*v for n, v in zip(needed, volumes)))
            for i in extras:
                if i in manual and i not in manual_loose:
                    extra = min(pending[i]-needed[i], stack_capacity[i]-needed[i], spare//volumes[i])
                    pending[i] = needed[i]+extra
                    spare -= extra*volumes[i]
            for i in manual_loose:
                pending[i] = stack_capacity[i] if auto else remaining[i]
            current, surfaces = _columns(template, pending, needed, sizes, scale, root,
                                         base, limit, control)
            if any(needed[i] for i in manual):
                return None
            if not any(pending[c[0]] for c in automatic):
                return current
            for x, y, z, choice in _fill(root, base, limit, automatic, pending, False,
                                         strategy, control, priority=needed, surfaces=surfaces):
                i, _, _, _, rotated = choice
                current.append(Placement(i, x/scale, y/scale, z/scale, rotated))
                pending[i] -= 1
                needed[i] = max(0, needed[i]-1)
            if not any(needed):
                if not extras:
                    return current
                volume = sum(volumes[pos.item] for pos in current)
                if volume > best_volume:
                    best, best_volume = current, volume
                if volume >= capacity or not any(pending):
                    break
        return best

    try:
        while True:
            control.checkpoint()
            reserved = [0]*len(quantities)
            space = capacity
            current = []
            for members in groups:
                flexible = not any(members.values())
                group = ({i: 1 for i in members if auto or remaining[i]} if flexible else members)
                if not group:
                    continue
                unit_volume = sum(volumes[i]*unit for i, unit in group.items())
                high = space//unit_volume
                for i, unit in group.items():
                    if i in manual:
                        high = min(high, stack_capacity[i]//unit)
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
                if flexible and low and space:
                    # Reserve at least one of each active member, then allow
                    # unequal quantities to fill any remaining space.
                    expanded = trial(reserved, group)
                    if expanded:
                        current = expanded
                        for i in group:
                            reserved[i] = 0
                        for pos in expanded:
                            if pos.item in group:
                                reserved[pos.item] += 1
                        space = capacity-sum(v*n for v, n in zip(volumes, reserved))
            if any(auto or remaining[i] for i in loose):
                current = trial(reserved, loose) or current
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


def _fill(root, base, limit, choices, remaining, auto, strategy, control, priority=None, surfaces=None):
    tops = {}
    for z, x, y, a, b in surfaces if surfaces is not None else [(base, *root)]:
        if z < limit:
            tops.setdefault(z, []).append((x, y, a, b))
    levels = list(tops)
    heapify(levels)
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


def _cover(surfaces, x, y, a, b, top, control):
    """Raise the occupied footprint, keeping disjoint rectangles around it."""
    result = []
    for z, left, bottom, width, depth in surfaces:
        control.checkpoint()
        right, back = left+width, bottom+depth
        x0, x1 = max(x, left), min(x+a, right)
        y0, y1 = max(y, bottom), min(y+b, back)
        if x0 >= x1 or y0 >= y1 or z >= top:
            result.append((z, left, bottom, width, depth))
            continue
        if left < x0:
            result.append((z, left, bottom, x0-left, depth))
        if x1 < right:
            result.append((z, x1, bottom, right-x1, depth))
        if bottom < y0:
            result.append((z, x0, bottom, x1-x0, y0-bottom))
        if y1 < back:
            result.append((z, x0, y1, x1-x0, back-y1))
        result.append((top, x0, y0, x1-x0, y1-y0))
    return result


def _columns(template, pending, needed, sizes, scale, root, base, limit, control):
    """Keep the user's XY coordinates and orientation, even on a partial layer."""
    surfaces = [(base, *root)]
    current = []
    active = list(enumerate(template))
    tops = {}
    level = 0
    while active:
        following = []
        for index, piece in active:
            control.checkpoint()
            i = piece.item
            h = sizes[3*i+2]
            z = base + level*h
            if not pending[i] or (level and z+h > limit):
                continue
            current.append(Placement(i, piece.x_mm, piece.y_mm, z/scale, piece.rotated))
            pending[i] -= 1
            needed[i] = max(0, needed[i]-1)
            tops[index] = z+h
            following.append((index, piece))
        active = following
        level += 1
    for piece in template:
        pending[piece.item] = 0
    if not any(pending):
        return current, []
    for index, top in tops.items():
        piece = template[index]
        a, b = sizes[3*piece.item:3*piece.item+2]
        if piece.rotated:
            a, b = b, a
        x, y = (int(Decimal(str(v))*scale) for v in (piece.x_mm, piece.y_mm))
        surfaces = _cover(surfaces, x, y, a, b, top, control)
    return current, surfaces


def repeat_layer(project, template, *, control):
    return pack(project, control=control, template=tuple(template))
