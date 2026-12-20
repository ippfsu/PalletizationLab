"""Bottom-up guillotine packing of rectangular bundle envelopes."""
from dataclasses import dataclass, field, replace
from decimal import Decimal
from heapq import heapify, heappop, heappush
from math import ceil, isfinite

from geometry.pallet_bounds import working_size
from models.kits import requirements
from optimization.search_control import SearchStopped
from optimization.short_bundles import CoveredBundle, assign, finish_group, search_heights
from optimization.bonding import improve_order, vertical as valid_columns


@dataclass(frozen=True)
class Placement:
    item: int
    x: float
    y: float
    z: float
    rotated: bool
    half_turned: bool = False
    flipped: bool = False
    short_boxes: int = field(default=0, repr=False)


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


def _aligned_surfaces(spaces, transpose, control):
    """Split at shared coordinates before joining across partial edges."""
    if len(spaces) < 2:
        return spaces
    # Limit fragmentation on irregular orders and keep the original strategies.
    if transpose:
        spaces = [(y, x, b, a) for x, y, a, b in spaces]
    cuts = sorted({edge for rect in spaces for edge in
                   (rect[0], rect[0]+rect[2])})
    if len(cuts)*len(spaces) > 16000:
        return [(y, x, b, a) for x, y, a, b in spaces] if transpose else spaces
    split = []
    for x, y, a, b in spaces:
        control.checkpoint()
        edges = [c for c in cuts if x <= c <= x+a]
        split.extend((start, y, end-start, b) for start, end in zip(edges, edges[1:]))
    joined = _surfaces(split, True, control)
    return [(y, x, b, a) for x, y, a, b in joined] if transpose else joined


def _parallel_rows(project):
    return (len(project.order) > 1 and project.optimization.layer_mode == "auto"
            and all(row.bundle.mode == "rectangular" and not row.kit for row in project.order)
            and len({row.bundle.bundle_height_mm for row in project.order}) == 1)


def _row_priority(row):
    b = row.bundle
    return (b.box_length_mm, b.box_width_mm, b.bundle_height_mm, row.kit,
            row.per_kit, row.quantity, b.boxes_per_bundle, row.box_quantity,
            b.mode, b.dxf_source or "", b.dxf_candidate_index, row.name)

def _single_rectangles(project, current, control):
    """Reuse the first single-product variant, including its preview origin and layer order."""
    from optimization.balance import Balance
    from optimization.rectangular import optimize_rectangular

    row, = project.order
    b, p, opt = row.bundle, project.pallet, project.optimization
    width, depth = working_size(p.length_mm, p.width_mm, p.max_overhang_mm, p.overhang_y)
    if (not current or p.base_height_mm + b.bundle_height_mm > p.max_total_height_mm
            or width * depth / (b.box_length_mm * b.box_width_mm) > 25000):
        return None
    variants = optimize_rectangular(
        pallet_length_mm=p.length_mm, pallet_width_mm=p.width_mm,
        base_height_mm=p.base_height_mm, max_total_height_mm=p.max_total_height_mm,
        bundle_length_mm=b.box_length_mm, bundle_width_mm=b.box_width_mm,
        bundle_height_mm=b.bundle_height_mm, boxes_per_bundle=b.boxes_per_bundle,
        max_overhang_mm=p.max_overhang_mm, width_overhang_mm=p.width_overhang_mm,
        objective=opt.objective, layer_mode=opt.layer_mode, allow_capacity_loss=opt.allow_capacity_loss,
        alternate_layers=opt.alternate_layers, minimum_support_percent=opt.minimum_support_percent,
        control=control)
    control.checkpoint()
    if not variants:
        return None
    variant = variants[0]
    capacity = variant.total_bundles
    if not opt.allow_capacity_loss and any(len(pallet) > capacity for pallet in current):
        return None
    dx, dy = variant.display_offset()
    count = capacity if project.auto_quantity else row.quantity
    # trim_scene consumes orientation batches in order of first appearance.
    shape_order = {}
    pattern = []
    for level, layer in enumerate(variant.layer_placements):
        z = p.base_height_mm + level * b.bundle_height_mm
        for pos in layer:
            shape_order.setdefault(pos.rotated, len(shape_order))
        for pos in sorted(layer, key=lambda pos: shape_order[pos.rotated]):
            control.checkpoint()
            # Plain rectangles have no directional marking. Keep identical layers grouped in reports.
            pattern.append(Placement(0, round(pos.x_mm + dx, 9), round(pos.y_mm + dy, 9),
                                     round(z, 9), pos.rotated))
        if len(pattern) >= count:
            break
    pallets = []
    for start in range(0, count, capacity):
        control.checkpoint()
        pallets.append(pattern[:count-start])
    short = row.box_quantity % b.boxes_per_bundle
    if not project.auto_quantity and short:
        pallets[-1][-1] = replace(pallets[-1][-1], short_boxes=short)
    if count % capacity and opt.layer_mode != "bond":
        balance = Balance(project, control)
        tail = balance.improve(pallets[-1])
        if opt.layer_mode == "vertical":
            tail = balance.spread_vertical(tail)
        pallets[-1] = tail
    return pallets


def pack(project, *, control, template=()):
    by_group = {}
    remaining = []
    for i, row in enumerate(project.order):
        if type(row.group) is not int or not 1 <= row.group <= 1000000:
            raise ValueError("Проверьте номер группы")
        by_group.setdefault(row.group, []).append(i)
        remaining.append(row.quantity)
    if len({project.order[p.item].group for p in template}) > 1:
        raise ValueError("На одной паллете разрешена только одна группа")

    pallets = []
    for group in sorted(by_group):
        # Resolve equal scores independently of table order. Keep original IDs for display.
        ids = sorted(by_group[group], key=lambda i: _row_priority(project.order[i]), reverse=True)
        local = {i: j for j, i in enumerate(ids)}
        original = replace(project, pallet=project.group_pallet(group), order=[project.order[i] for i in ids])
        subset = search_heights(original)
        layer = tuple(replace(p, item=local[p.item], short_boxes=0) for p in template if p.item in local)
        try:
            result, rest = _pack_group(subset, control=control, template=layer)
        except ValueError as exc:
            raise ValueError(f"Группа № {group}. {exc}") from exc
        # Multiple DXF positions can still improve support by changing orientation
        # even when every footprint reserves its full bounding rectangle.
        modes = {row.bundle.mode for row in subset.order}
        vertical = subset.optimization.layer_mode == "vertical"
        if not layer and (modes & {"polygonal", "polygonal_stack"} or
                          (len(ids) > 1 and modes != {"rectangular"})):
            from optimization.mixed_contours import compare_contours
            trial, left = compare_contours(subset, result, rest, control)
            if not vertical or all(valid_columns(subset, pallet) for pallet in trial):
                result, rest = trial, left
        uniform = None
        if (not layer and len(ids) == 1 and modes == {"rectangular"}
                and not subset.order[0].kit and not control.stop_reason):
            try:
                uniform = _single_rectangles(subset, result, control)
            except SearchStopped:
                if control.cancelled:
                    raise
        if uniform is not None:
            result = uniform
            if not subset.auto_quantity:
                rest = [0]
        elif not layer and not control.stop_reason:
            from optimization.balance import Balance
            balance = Balance(subset, control)
            parallel = _parallel_rows(subset)
            try:
                previous = None
                for n, pallet in enumerate(result):
                    control.checkpoint()
                    # Reuse only consecutive identical inputs in this group.
                    if pallet == previous:
                        result[n] = result[n-1].copy()
                        continue
                    previous = pallet
                    improved = balance.improve(pallet)
                    if parallel:
                        improved = balance.center_rows(improved)
                    if vertical:
                        improved = balance.spread_vertical(improved)
                    if not vertical or valid_columns(subset, improved):
                        result[n] = improved
                opt = subset.optimization
                if opt.layer_mode == "bond" or (opt.layer_mode == "auto" and opt.alternate_layers):
                    result, rest = improve_order(subset, result, rest, control)
            except SearchStopped:
                if control.cancelled:
                    raise
        try:
            result = finish_group(original, result, rest, control, manual=bool(layer))
        except CoveredBundle as exc:
            raise ValueError(f"Группа № {group}. {CoveredBundle(ids[exc.item])}") from exc
        except ValueError as exc:
            raise ValueError(f"Группа № {group}. {exc}") from exc
        if (not layer and not control.stop_reason and original.optimization.layer_mode == "auto"
                and modes == {"rectangular"} and len(ids) > 1):
            # Use actual short heights and preserve the last valid layout on timeout.
            try:
                balance = Balance(original, control)
                for n, pallet in enumerate(result):
                    result[n] = balance.compact_layers(pallet)
            except SearchStopped:
                if control.cancelled:
                    raise
        for pallet in result:
            pallets.append([replace(pos, item=ids[pos.item]) for pos in pallet])
        for i, qty in zip(ids, rest):
            remaining[i] = qty
    return pallets, remaining


def footprint_area(project, pallets, control):
    """Sum XY bounding areas across pallets, including every layer."""
    area = 0.
    for pallet in pallets:
        x = y = float("inf")
        right = back = -float("inf")
        for n, pos in enumerate(pallet):
            if n % 256 == 0:
                control.checkpoint()
            b = project.order[pos.item].bundle
            a, c = b.box_length_mm, b.box_width_mm
            if pos.rotated:
                a, c = c, a
            x, y = min(x, pos.x), min(y, pos.y)
            right, back = max(right, pos.x+a), max(back, pos.y+c)
        if pallet:
            area += (right-x)*(back-y)
    return round(area, 6)


def _packing_grid(dimensions, template=()):
    # Common integer units keep contact edges exact, including decimal DXF sizes.
    values = [Decimal(str(d)) for d in dimensions]
    coords = [Decimal(str(v)) for piece in template for v in (piece.x_mm, piece.y_mm)]
    scale = 10 ** max(0, -min(d.as_tuple().exponent for d in values + coords))
    length, width, base, limit, mx, my, *sizes = [int(d * scale) for d in values]
    root = (-mx, -my, length + 2*mx, width + 2*my)
    choices = []
    for i in range(len(sizes)//3):
        a, b, h = sizes[3*i:3*i+3]
        choices.append((i, a, b, h, False))
        if a != b:
            choices.append((i, b, a, h, True))
    return root, base, limit, choices, sizes, scale


def _pack_group(project, *, control, template, available=None, extra_deck_only=(), later=()):
    p = project.pallet
    working_size(p.length_mm, p.width_mm, p.max_overhang_mm, p.overhang_y)
    if p.max_total_height_mm <= p.base_height_mm:
        raise ValueError("Максимальная высота группы должна превышать высоту основания.")
    dimensions = [p.length_mm, p.width_mm, p.base_height_mm, p.max_total_height_mm]
    if not all(isfinite(d) and d >= 0 for d in dimensions):
        raise ValueError("Проверьте размеры паллеты и свес")
    dimensions.extend((p.max_overhang_mm, p.overhang_y))
    if template:
        from models.mixed_manual import MixedLayer
        layer = MixedLayer(project, [])
        layer.placements.extend(template)
        report = layer.validate(repeat=True, checkpoint=control.checkpoint)
        if report.errors:
            raise ValueError(report.message())
    quantities = []
    for row in project.order:
        b = row.bundle
        xyz = b.box_length_mm, b.box_width_mm, b.bundle_height_mm
        if not all(isfinite(d) and d > 0 for d in xyz) or not 1 <= row.quantity <= 2147483647:
            raise ValueError(f"Проверьте размеры и количество для {row.name}")
        dimensions.extend(xyz)
        quantities.append(row.quantity)

    root, base, limit, choices, sizes, scale = _packing_grid(dimensions, template)
    deck_only = {i for i, row in enumerate(project.order) if row.bundle.mode == "polygonal"}
    deck_only.update(extra_deck_only)
    groups = requirements(project)
    if groups or template:
        short_tops = {}
        if template and not project.auto_quantity:
            manual = {piece.item for piece in template}
            linked = {project.order[i].kit for i in manual} - {0}
            if linked:
                linked.add(0)  # Independent rows may fill gaps between kits.
            for i, row in enumerate(project.order):
                if i not in manual and row.kit not in linked:
                    continue
                boxes = row.box_quantity % row.bundle.boxes_per_bundle
                if boxes and i not in later:
                    short_tops[i] = boxes, row.bundle.height_for(boxes)
        return _pack_kits(project, groups, root, base, limit, choices, sizes, scale,
                          quantities if available is None else available, control, template, deck_only,
                          short_tops=short_tops, single=available is not None)

    auto = project.auto_quantity
    total = sum(quantities)
    capacity = root[2] * root[3] * (limit-base)
    best = best_score = best_decks = best_area = None
    strategies = ("volume", "grid", "height", "original")
    if len(quantities) == 1 and len(choices) == 2:
        strategies += ("straight", "turned")
    parallel = _parallel_rows(project)
    if parallel:
        strategies += ("short_x", "short_y")
    for number, strategy in enumerate(strategies):
        options = choices
        if strategy in ("short_x", "short_y"):
            # A locally preferable orientation can leave too little depth
            # for a complete row of the next product.
            options = [c for c in choices if c[1] == c[2] or (c[1] < c[2]) == (strategy == "short_x")]
        if strategy in ("straight", "turned"):
            options = [c for c in choices if c[4] == (strategy == "turned")]
        remaining = quantities.copy()
        pallets = []
        left = total
        volume = 0
        deck_areas = []
        try:
            while left:
                current = []
                placements = _fill(root, base, limit, options, remaining, auto, strategy, control,
                                   deck_only=deck_only, columns=project.optimization.layer_mode == "vertical")
                for x, y, z, choice in placements:
                    i, a, b, h, rotated = choice
                    if not current:
                        pallets.append(current)
                        deck_areas.append(0)
                    current.append(Placement(i, x/scale, y/scale, z/scale, rotated))
                    volume += a*b*h
                    if z == base:
                        deck_areas[-1] += a*b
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
            score = (volume,) if auto else (-left, -len(pallets))
            if parallel and not auto and not left and len(pallets) == 1:
                # The inventory is identical. Prefer fewer full-height levels.
                score += (-max(pos.z for pos in pallets[0]),)
            # Compare like loads only. A narrow tower or a redistributed tail
            # must not displace a full pallet just because its outline is smaller.
            if best is not None and (score < best_score or (score == best_score and deck_areas != best_decks)):
                continue
            area = footprint_area(project, pallets, control)
        except SearchStopped:
            if control.cancelled:
                raise
            return best or (pallets, remaining)

        if best is None or score > best_score or area < best_area:
            best = pallets, remaining
            best_score, best_decks, best_area = score, deck_areas, area
        # Minimum pallet count alone does not imply minimum footprint.
        if (not pallets and number == 0) or (pallets and volume == len(pallets)*capacity):
            break
    return best


def _center_kit_load(project, items, control):
    """Move a separate upper group only within a fully covered rectangular deck."""
    from shapely import box, union_all

    pallet = project.pallet
    base, upper = [], []
    sizes = {}
    for i, pos in enumerate(items):
        control.checkpoint()
        row = project.order[pos.item]
        b = row.bundle
        sizes[i] = ((b.box_width_mm, b.box_length_mm) if pos.rotated
                    else (b.box_length_mm, b.box_width_mm))
        (base if row.kit else upper).append(i)

    def bounds(indices):
        return (min(items[i].x for i in indices), min(items[i].y for i in indices),
                max(items[i].x + sizes[i][0] for i in indices),
                max(items[i].y + sizes[i][1] for i in indices))

    if base and upper:
        z = min(items[i].z for i in upper)
        tops = {i: items[i].z + project.order[items[i].item].bundle.bundle_height_mm
                for i in base}
        if abs(max(tops.values()) - z) < 1e-8:
            deck = union_all([box(items[i].x, items[i].y, items[i].x + sizes[i][0],
                                  items[i].y + sizes[i][1]) for i, top in tops.items()
                              if abs(top-z) < 1e-8]).buffer(1e-8, join_style="mitre")
            x, y, right, back = bounds(upper)
            if deck.covers(box(x, y, right, back)):
                a, b, c, d = bounds(base)
                dx, dy = (a+c-x-right)/2, (b+d-y-back)/2
                # A supported rectangle can stop at the centre or a deck edge.
                offsets = [0.0, 0.0]
                for axis, delta in enumerate((dx, dy)):
                    start, end = (y, back) if axis else (x, right)
                    shifts = {delta}
                    for i, top in tops.items():
                        if abs(top-z) < 1e-8:
                            edge = items[i].y if axis else items[i].x
                            shifts.update((edge-start, edge+sizes[i][axis]-end))
                    for shift in sorted(shifts, key=lambda step: abs(step-delta)):
                        control.checkpoint()
                        if not min(0, delta) <= shift <= max(0, delta):
                            continue
                        u, v = (offsets[0], shift) if axis else (shift, 0)
                        if deck.covers(box(x+u, y+v, right+u, back+v)):
                            offsets[axis] = shift
                            break
                for i in upper:
                    items[i] = replace(items[i], x=items[i].x+offsets[0], y=items[i].y+offsets[1])
    x, y, right, back = bounds(range(len(items)))
    dx, dy = (pallet.length_mm-x-right)/2, (pallet.width_mm-y-back)/2
    return [replace(pos, x=pos.x+dx, y=pos.y+dy) for pos in items]


def _pack_kits(project, groups, root, base, limit, choices, sizes, scale, quantities, control, template, deck_only, *,
               short_tops, single=False):
    """Commit a pallet only after a trial has placed every reserved kit member."""
    auto = project.auto_quantity
    remaining = quantities.copy()
    volumes = [a*b*h for a, b, h in zip(sizes[::3], sizes[1::3], sizes[2::3])]
    capacity = root[2]*root[3]*max(0, limit-base)
    loose = [i for i, row in enumerate(project.order) if not row.kit]
    manual = {piece.item for piece in template}
    manual_loose = manual.intersection(loose)
    support = None
    if not template and loose and any(r.kit and r.bundle.mode != "rectangular" for r in project.order):
        from optimization.mixed_support import MaterialSupport
        support = MaterialSupport(project, control)
    stack_capacity = [0]*len(quantities)
    for piece in template:
        stack_capacity[piece.item] += 1 if piece.item in deck_only else max(1, (limit-base)//sizes[3*piece.item+2])
    automatic = [choice for choice in choices if choice[0] not in manual]
    groups = sorted(groups.values(), key=lambda g: sum(volumes[i]*g[i] for i in g), reverse=True)
    total = sum(quantities)
    pallets = []

    partial = {i for group in groups if manual.intersection(group) for i in group if i not in manual}
    nested = bool(partial) and any(project.order[i].bundle.mode in ("polygonal", "polygonal_stack")
                                   for i in manual | partial)

    def trial(reserved, extras=()):
        best = None
        best_score = None
        strategies = ("volume", "grid", "height", "original", "area")
        if extras and not template and any(reserved):
            strategies += ("bridge", "bridge_grid", "bridge_y", "bridge_grid_y")
        # Different kit ratios can require separate stacks even for rectangles:
        # filling the deck first may strand the last bundle of each row.
        missing_rows = sum(reserved[i] > 0 for i in partial)
        if missing_rows and (nested or extras or missing_rows > 1):
            strategies += ("contour",)
        requested = reserved.copy()
        for i in extras:
            requested[i] = max(reserved[i], capacity//volumes[i]) if auto else remaining[i]
        for i in manual_loose:
            requested[i] = stack_capacity[i] if auto else remaining[i]
        # A trial may reserve only some copies of a kit. The last bundle
        # is short only when this trial consumes the entire remaining row.
        final_tops = {i: top for i, top in short_tops.items() if requested[i] == remaining[i]}
        for strategy in strategies:
            pending = requested.copy()
            needed = reserved.copy()
            current, surfaces = _columns(template, pending, needed, sizes, scale, root,
                                         base, limit, control, deck_only, final_tops)
            if any(needed[i] for i in manual):
                return None
            if not any(pending[c[0]] for c in automatic):
                return current
            if strategy == "contour":
                # Rebuild surfaces around both fixed and nested columns so
                # loose rows can still use the remaining deck and full tops.
                from optimization.mixed_contours import complete_columns
                missing = {i: n for i, n in enumerate(needed) if n}
                added = complete_columns(project, current, missing, final_tops, control)
                if not added:
                    continue
                pending = requested.copy()
                needed = reserved.copy()
                current, surfaces = _columns([*template, *added], pending, needed, sizes, scale, root,
                                             base, limit, control, deck_only, final_tops)
                if any(needed):
                    continue
            short_heights = {i: ceil(Decimal(str(round(height, 9)))*scale) for i, (_, height) in final_tops.items()
                             if i not in manual}
            for x, y, z, choice in _fill(root, base, limit, automatic, pending, False,
                                         strategy, control, priority=needed, surfaces=surfaces, deck_only=deck_only,
                                         columns=not template and project.optimization.layer_mode == "vertical",
                                         short_heights=short_heights):
                i, _, _, _, rotated = choice
                boxes = final_tops[i][0] if i in short_heights and pending[i] == 1 else 0
                current.append(Placement(i, x/scale, y/scale, z/scale, rotated, short_boxes=boxes))
                pending[i] -= 1
                needed[i] = max(0, needed[i]-1)
            if not any(needed):
                if not extras and (template or not any(reserved)):
                    return current
                volume = sum(volumes[pos.item] for pos in current)
                deck_area = sum(sizes[3*p.item]*sizes[3*p.item+1] for p in current if p.z == base/scale)
                score = volume, deck_area, -footprint_area(project, [current], control)
                if best_score is None or score > best_score:
                    best, best_score = current, score
                if (volume >= capacity and not partial) or (partial and len(current) == sum(requested)):
                    break
        return best

    try:
        while True:
            control.checkpoint()
            reserved = [0]*len(quantities)
            space = capacity
            current = []
            for group in groups:
                # A partially specified kit is bounded by its fixed slots.
                # Summing nominal volumes would count nested cutouts twice.
                by_slots = not partial.isdisjoint(group) or (short_tops and not manual.isdisjoint(group))
                unit_volume = 0 if by_slots else sum(volumes[i]*unit for i, unit in group.items())
                bounds = [space//unit_volume] if unit_volume else []
                for i, unit in group.items():
                    if i in manual:
                        slots = stack_capacity[i] + int(i in short_tops and i not in deck_only)
                        bounds.append(slots//unit)
                    if not auto:
                        bounds.append(remaining[i]//unit)
                high = min(bounds)
                low = 0
                # Try the upper bound first. Regular grids often reach it.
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
            if any(auto or remaining[i] for i in loose):
                current = trial(reserved, loose) or current
            if not current:
                break
            if not template and project.optimization.layer_mode != "vertical":
                current = _center_kit_load(project, current, control)
                if support:
                    current = support.improve(current)
            pallets.append(current)
            if auto or single:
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


def _choose(choices, remaining, auto, length, width, height, strategy, reserved=None, short_heights=()):
    best = score = None
    for choice in choices:
        i, a, b, h, _ = choice
        if short_heights and i in short_heights and remaining[i] == 1:
            h = short_heights[i]
        if (not auto and not remaining[i]) or a > length or b > width or h > height:
            continue
        count = (length//a) * (width//b)
        volume = a*b*h
        priority = volume
        if strategy in ("grid", "bridge_grid", "bridge_grid_y"):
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


def _fill(root, base, limit, choices, remaining, auto, strategy, control, priority=None,
          surfaces=None, deck_only=(), columns=False, terminal=(), short_heights=()):
    tops = {}
    for z, x, y, a, b in surfaces if surfaces is not None else [(base, *root)]:
        if z < limit:
            tops.setdefault(z, []).append((x, y, a, b))
    levels = list(tops)
    heapify(levels)
    while levels:
        control.checkpoint()
        z = heappop(levels)
        available = choices if z == base or not deck_only else [c for c in choices if c[0] not in deck_only]
        spaces = tops.pop(z)
        vertical = strategy in ("grid", "height", "short_y")
        if strategy != "original":
            spaces = _surfaces(spaces, vertical, control)
        if strategy.startswith("bridge") and not any(priority or ()):
            spaces = _aligned_surfaces(spaces, strategy.endswith("_y"), control)
        heapify(spaces)
        while spaces:
            control.checkpoint()
            x, y, l, w = heappop(spaces)
            choice = _choose(available, remaining, auto, l, w, limit-z, strategy, priority, short_heights)
            if choice is None:
                continue
            _, a, b, h, _ = choice
            yield x, y, z, choice
            if columns and choice[0] not in deck_only:
                top = z+h
                while top+h <= limit and (auto or remaining[choice[0]]):
                    control.checkpoint()
                    yield x, y, top, choice
                    top += h
            if l > a:
                heappush(spaces, (x+a, y, l-a, w if vertical else b))
            if w > b:
                heappush(spaces, (x, y+b, a if vertical else l, w-b))
            # The caller decrements the count after each yield. A final short
            # bundle closes this footprint even when there is headroom.
            if choice[0] in short_heights and not remaining[choice[0]]:
                continue
            if not columns and choice[0] not in terminal and z+h < limit:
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


def _columns(template, pending, needed, sizes, scale, root, base, limit, control, deck_only, short_tops):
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
            if not pending[i]:
                continue
            boxes = 0
            if pending[i] == 1 and i in short_tops:
                boxes, height = short_tops[i]
                if round(z/scale + height, 9) > limit/scale:
                    continue
            elif level and z+h > limit:
                continue
            current.append(Placement(i, piece.x_mm, piece.y_mm, z/scale, piece.rotated,
                                     piece.half_turned, piece.flipped, short_boxes=boxes))
            pending[i] -= 1
            needed[i] = max(0, needed[i]-1)
            # No automatic placement may use a short bundle as support.
            tops[index] = limit if boxes else z+h
            if not boxes and i not in deck_only:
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

def repeat_current(project, pallets, number, template, *, control):
    """Replace one physical pallet, keeping other pallets and their stock reserved."""
    from collections import Counter

    group = project.order[template[0].item].group
    ids = [i for i, row in enumerate(project.order) if row.group == group]
    ids.sort(key=lambda i: _row_priority(project.order[i]), reverse=True)
    local = {i: j for j, i in enumerate(ids)}
    if any(piece.item not in local for piece in template):
        raise ValueError("На одной паллете разрешена только одна группа.")
    reserved = Counter()
    later = set()
    for n, pallet in enumerate(pallets, 1):
        control.checkpoint()
        if n != number:
            reserved.update(pos.item for pos in pallet)
        if n > number:
            later.update(local[pos.item] for pos in pallet if pos.item in local)
    subset = replace(project, pallet=project.group_pallet(group), order=[project.order[i] for i in ids])
    available = [max(0, project.order[i].quantity-reserved[i]) for i in ids]
    layer = tuple(replace(piece, item=local[piece.item], short_boxes=0) for piece in template)
    result, _ = _pack_group(search_heights(subset), control=control, template=layer,
                            available=available, later=later)
    control.checkpoint()
    if not result or not set(local[p.item] for p in template).issubset(pos.item for pos in result[0]):
        raise ValueError("Не хватает свободных пачек или полного комплекта для выбранного слоя. "
                         "Прежняя раскладка сохранена.")
    updated = list(pallets)
    updated[number-1] = [replace(pos, item=ids[pos.item]) for pos in result[0]]
    previous = Counter()
    for i, pallet in enumerate(updated):
        updated[i] = assign(project, pallet, previous, control.checkpoint)
        previous.update(pos.item for pos in pallet)
    return updated, None
