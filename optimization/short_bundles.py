"""Resolve the last, partial bundle of each exact mixed-order row."""
from collections import Counter
from dataclasses import replace

from shapely import STRtree

from models.kits import incomplete, requirements
from optimization.search_control import SearchStopped, continue_search


class CoveredBundle(ValueError):
    def __init__(self, item):
        self.item = item
        super().__init__(f"Для неполной пачки позиции № {item+1} нет свободного места сверху. "
                         "Перенесите её на верх стопки или на другую паллету.")


def search_heights(project):
    """Keep the nominal reserve unless the row is a single short bundle too tall at nominal height."""
    if project.auto_quantity:
        return project
    headroom = project.pallet.max_total_height_mm - project.pallet.base_height_mm
    rows = list(project.order)
    for i, row in enumerate(rows):
        if (row.quantity == 1 and 0 < row.box_quantity < row.bundle.boxes_per_bundle
                and row.bundle.bundle_height_mm > headroom):
            rows[i] = replace(row, bundle=replace(row.bundle, boxes_per_bundle=row.box_quantity))
    return replace(project, order=rows)


def partials(project, counts, previous):
    """The short bundle stays in the remainder until the last unit is placed."""
    if project.auto_quantity:
        return {}
    result = {}
    for i, count in counts.items():
        row = project.order[i]
        if count and previous.get(i, 0) + count == row.quantity and row.box_quantity:
            short = row.box_quantity % row.bundle.boxes_per_bundle
            if short:
                result[i] = short
    return result


def assign(project, pallet, previous, checkpoint=continue_search):
    """Mark exposed instances without moving cargo. Re-evaluate after local edits."""
    from models.mixed_manual import MixedLayer, Piece

    shorts = partials(project, Counter(p.item for p in pallet), previous)
    if not shorts and not any(p.short_boxes for p in pallet):
        return pallet
    chosen = {}
    tree = None
    highest = max(p.z for p in pallet)
    for item, boxes in shorts.items():
        candidates = [i for i, p in enumerate(pallet) if p.item == item]
        candidates.sort(key=lambda i: (pallet[i].short_boxes != boxes, -pallet[i].z))
        for i in candidates:
            checkpoint()
            if pallet[i].z < highest - 1e-8:
                if tree is None:
                    layer = MixedLayer(project, [])
                    shapes = []
                    for p in pallet:
                        checkpoint()
                        shapes.append(layer.profile(Piece(p.x, p.y, p.rotated, p.item,
                                                          p.half_turned, p.flipped)))
                    tree = STRtree(shapes)
                if any(pallet[j].z > pallet[i].z + 1e-8 and
                       shapes[i].intersection(shapes[j]).area > 1e-8
                       for j in tree.query(shapes[i])):
                    continue
            chosen[i] = boxes
            break
        else:
            raise CoveredBundle(item)
    return [p if p.short_boxes == chosen.get(i, 0) else replace(p, short_boxes=chosen.get(i, 0))
            for i, p in enumerate(pallet)]


def _rebuild(project, counts, previous, control, *, single=False):
    """Place full bundles first and never create a surface above a short one."""
    from models.mixed_manual import MixedLayer
    from optimization.balance import Balance
    from optimization.mixed import Placement, _fill, _packing_grid

    shorts = partials(project, counts, previous)
    deck = project.pallet
    base = deck.base_height_mm
    groups = requirements(project)
    # Temporary choices distinguish the last bundle without changing order or kit IDs.
    kinds = [(i, 0, count-1 if i in shorts else count) for i, count in counts.items()]
    kinds += [(i, boxes, 1) for i, boxes in shorts.items()]
    kinds = [entry for entry in kinds if entry[2]]
    sizes = [project.order[i].bundle for i, _, _ in kinds]
    values = [deck.length_mm, deck.width_mm, base, deck.max_total_height_mm,
              deck.max_overhang_mm, deck.overhang_y]
    for b, (_, boxes, _) in zip(sizes, kinds):
        values.extend((b.box_length_mm, b.box_width_mm, b.height_for(boxes)))
    root, floor, limit, choices, _, scale = _packing_grid(values)
    if single:
        volume = sum(a*b*h*kinds[j][2] for j, a, b, h, rotated in choices if not rotated)
        if volume > root[2]*root[3]*(limit-floor):
            return None
    terminal = {j for j, (_, boxes, _) in enumerate(kinds) if boxes}
    deck_only = {j for j, b in enumerate(sizes) if b.mode == "polygonal"}
    best = None
    for strategy in ("volume", "height", "grid", "original"):
        remaining = [n for _, _, n in kinds]
        trial = []
        prior = previous.copy()
        while any(remaining):
            current = []
            right = back = 0
            for x, y, z, (j, a, b, _, rotated) in _fill(
                    root, floor, limit, choices, remaining, False, strategy, control,
                    priority=[not boxes for _, boxes, _ in kinds], deck_only=deck_only, terminal=terminal):
                right, back = max(right, x+a), max(back, y+b)
                i, boxes, _ = kinds[j]
                current.append(Placement(i, x/scale, y/scale, z/scale, rotated, short_boxes=boxes))
                remaining[j] -= 1
            if single and any(remaining):
                break
            placed = Counter(p.item for p in current)
            if not current or any(incomplete(groups, placed)):
                break
            if partials(project, placed, prior) != {p.item: p.short_boxes for p in current if p.short_boxes}:
                break
            dx = (deck.length_mm - (root[0]+right)/scale)/2
            dy = (deck.width_mm - (root[1]+back)/scale)/2
            current = [replace(p, x=p.x+dx, y=p.y+dy) for p in current]
            if single:
                centered = Balance(project, control).center_rows(current)
                if centered != current:
                    report = MixedLayer(project, centered).validate(checkpoint=control.checkpoint)
                    if not report.errors:
                        return [centered]
            if MixedLayer(project, current).validate(checkpoint=control.checkpoint).errors:
                break
            trial.append(current)
            prior.update(placed)
        else:
            if len(trial) == 1:
                return trial
            if best is None or len(trial) < len(best):
                best = trial
    return best


def finish_group(project, pallets, rest, control, *, manual):
    if project.auto_quantity or not any(r.box_quantity % r.bundle.boxes_per_bundle for r in project.order):
        return pallets
    previous = Counter()
    result = []

    def check_cancel():
        # A timed-out search can still return a valid result. Always check its last bundles.
        if control.cancelled:
            control.checkpoint()

    for n, pallet in enumerate(pallets):
        try:
            result.append(assign(project, pallet, previous, check_cancel))
        except CoveredBundle:
            if manual:
                raise
            try:
                repaired = _rebuild(project, Counter(p.item for p in pallet), previous, control)
            except SearchStopped:
                if control.cancelled:
                    raise
                # Only expose verified pallets if the repair ran out of search time.
                for pending in pallets[n:]:
                    for pos in pending:
                        rest[pos.item] += 1
                break
            if not repaired:
                raise
            result.extend(repaired)
        previous.update(p.item for p in pallet)
    if not manual and not control.stop_reason:
        try:
            if len(project.order) == 1 and not project.order[0].kit and not any(rest):
                _merge_last_short(project, result, control)
            elif (project.optimization.layer_mode == "auto"
                  and all(row.bundle.mode == "rectangular" for row in project.order)):
                _finish_rectangles(project, result, rest, previous, control)
        except SearchStopped:
            if control.cancelled:
                raise
            # The original pallets already satisfy the top-only rule.
    return result


def _finish_rectangles(project, pallets, rest, placed, control):
    """Retry a complete kit skipped at nominal height, then try combining the last two pallets."""
    if any(rest):
        # Only the last copy can gain space from a short bundle. Earlier copies
        # would have full height and were already tried by the main search.
        for units in requirements(project).values():
            control.checkpoint()
            if any(rest[i] < n for i, n in units.items()) or not partials(project, units, placed):
                continue
            trial = _rebuild(project, units, placed, control, single=True)
            if trial:
                pallets.extend(trial)
                placed.update(units)
                for i, n in units.items():
                    rest[i] -= n

    if len(pallets) < 2:
        return
    tail = pallets[-2:]
    if not any(p.short_boxes for pallet in tail for p in pallet):
        return
    counts = Counter(p.item for pallet in tail for p in pallet)
    trial = _rebuild(project, counts, placed - counts, control, single=True)
    if trial:
        pallets[-2:] = trial


def _merge_last_short(project, pallets, control):
    """Try the unused headroom above an identical rectangular bundle."""
    from models.mixed_manual import MixedLayer

    if len(pallets) < 2 or len(pallets[-1]) != 1:
        return
    row = project.order[0]
    boxes = pallets[-1][0].short_boxes
    if not boxes or row.bundle.mode != "rectangular":
        return
    previous = pallets[-2]
    deck = project.pallet
    bundle = row.bundle
    highest = max(p.z for p in previous)
    z = round(highest + bundle.bundle_height_mm, 9)
    if round(z + bundle.height_for(boxes), 9) > deck.max_total_height_mm:
        return

    def distance(p):
        a, b = bundle.box_length_mm, bundle.box_width_mm
        if p.rotated:
            a, b = b, a
        return (2*p.x + a - deck.length_mm)**2 + (2*p.y + b - deck.width_mm)**2

    support = min((p for p in previous if p.z == highest), key=distance)
    merged = previous + [replace(support, z=z, short_boxes=boxes)]
    if not MixedLayer(project, merged).validate(checkpoint=control.checkpoint).errors:
        pallets[-2:] = [merged]
