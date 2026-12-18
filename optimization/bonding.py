"""Geometric interlayer contact scores, independent of weight and material strength."""
from collections import defaultdict
from dataclasses import replace

from shapely import STRtree, box

from optimization.search_control import SearchStopped


def contact(lower, upper, control):
    """Minimum support and mean probability of contacting different lower bundles."""
    tree = STRtree(lower)
    minimum, total = 1., 0.
    for shape in upper:
        control.checkpoint()
        parts = [shape.intersection(lower[i]).area / shape.area for i in tree.query(shape)]
        supported = min(1., sum(parts))
        minimum = min(minimum, supported)
        total += max(0., supported**2 - sum(p*p for p in parts))
    return minimum*100, total/len(upper)


def _quarter_turn(layer):
    """Turn a square envelope in place without changing its overhang."""
    left, bottom = min(p.x_mm for p in layer), min(p.y_mm for p in layer)
    right, top = max(p.right for p in layer), max(p.top for p in layer)
    if abs((right-left)-(top-bottom)) > 1e-8:
        return None
    return [replace(p, x_mm=left+top-p.top, y_mm=bottom+p.x_mm-left,
                    length_mm=p.width_mm, width_mm=p.length_mm, rotated=not p.rotated,
                    half_turned=p.half_turned ^ p.rotated) for p in layer]


def rank_layers(variants, geometry, threshold, loss, control):
    """Compare equal-size cyclic layers, preserving the original capacity by default."""
    from optimization.polygonal_stack import _profiles
    from optimization.rectangular import _half_turn_layer

    if not variants or variants[0].layers < 2:
        return variants
    original = variants[0].total_bundles
    scores = {}
    cache = {}

    def shapes(layer):
        if id(layer) not in cache:
            profiles = (_profiles(geometry, layer, control) if geometry is not None else
                        [box(p.x_mm, p.y_mm, p.right, p.top) for p in layer])
            cache[id(layer)] = layer, profiles
        return cache[id(layer)][1]

    try:
        for v in variants:
            control.checkpoint()
            base = v.placements
            best = (0., 100.)
            second = base
            options = [_half_turn_layer(base)]
            quarter = _quarter_turn(base)
            if quarter:
                options.append(quarter)
            if not v.polygonal:
                options.extend(other.placements for other in variants if other is not v)
            for index, layer in enumerate(options):
                if len(layer) != len(base):
                    continue
                a, b = shapes(base), shapes(layer)
                ab, forward = contact(a, b, control)
                ba, back = contact(b, a, control)
                support = min(ab, ba)
                score = round((forward+back)/2, 9), support
                limit = max(50., threshold) if index == 0 else threshold
                if support+1e-7 >= limit and score > best:
                    best, second = score, layer
            v.layer_placements = [second if i % 2 else base for i in range(v.layers)]
            v.alternating_used = second is not base
            v.minimum_support_percent = best[1]
            v.stack_note = "A/B · перевязка" if v.alternating_used else "Повтор A · подходящей перевязки нет"
            scores[id(v)] = best[0] if loss or v.total_bundles >= original else 0.
    except SearchStopped:
        if control.cancelled:
            raise
        return variants
    return sorted(variants, key=lambda v: (-scores.get(id(v), 0.), -v.total_bundles, v.footprint_area))


def vertical(project, pallet):
    tops = {}
    for p in sorted(pallet, key=lambda pos: pos.z):
        key = p.item, p.x, p.y, p.rotated, p.half_turned, p.flipped
        if abs(p.z-tops.get(key, project.pallet.base_height_mm)) > 1e-7:
            return False
        tops[key] = p.z + project.order[p.item].bundle.bundle_height_mm
    return True


def _rotate(project, layer, turns):
    deck = project.pallet
    result = []
    for pos in layer:
        bundle = project.order[pos.item].bundle
        w, h = bundle.box_length_mm, bundle.box_width_mm
        if pos.rotated:
            w, h = h, w
        x, y = pos.x-deck.length_mm/2, pos.y-deck.width_mm/2
        for _ in range(turns):
            x, y, w, h = -y-h, x, h, w
        x, y = x+deck.length_mm/2, y+deck.width_mm/2
        if (max(-x, x+w-deck.length_mm) > deck.max_overhang_mm+1e-8
                or max(-y, y+h-deck.width_mm) > deck.overhang_y+1e-8):
            return None
        angle = (pos.rotated + 2*pos.half_turned + turns) % 4
        result.append(replace(pos, x=x, y=y, rotated=bool(angle%2), half_turned=angle >= 2))
    return result


def bond_mixed(project, pallet, control):
    """Rotate entire odd levels only when no bundle spans a layer boundary."""
    from optimization.mixed_support import MaterialSupport

    levels = defaultdict(list)
    for p in pallet:
        levels[round(p.z, 9)].append(p)
    if len(levels) < 2:
        return pallet, 0.
    layers = [levels[z] for z in sorted(levels)]
    audit = MaterialSupport(project, control)
    for lower, upper in zip(layers, layers[1:]):
        if any(abs(audit.top(p)-upper[0].z) > 1e-7 for p in lower):
            return pallet, 0.

    transitions = {}

    def measure(groups):
        # Repeated levels have identical XY contacts regardless of elevation.
        minimum, total = 100., 0.
        previous = None
        for layer in groups:
            control.checkpoint()
            current = tuple(replace(p, z=0.) for p in layer)
            if previous is not None:
                key = previous, current
                if key not in transitions:
                    transitions[key] = contact([audit.shape(p) for p in previous],
                                               [audit.shape(p) for p in current], control)
                support, value = transitions[key]
                minimum = min(minimum, support)
                total += value
            previous = current
        return minimum, total/(len(groups)-1)

    minimum, score = measure(layers)
    best = pallet
    threshold = project.optimization.minimum_support_percent
    if minimum+1e-7 < threshold:
        score = -1.
    if project.optimization.layer_mode == "auto":
        threshold = max(threshold, minimum)
    for turns in (1, 2, 3):
        trial = [_rotate(project, layer, turns) if i%2 else layer for i, layer in enumerate(layers)]
        if any(layer is None for layer in trial):
            continue
        support, value = measure(trial)
        if support+1e-7 >= threshold and value > score+1e-9:
            best, score = [p for layer in trial for p in layer], value
    return best, score


def improve_order(project, pallets, rest, control):
    """Compare rotation plans and, by explicit opt-in, a smaller square footprint."""
    from optimization.mixed import _pack_group

    cache = {}

    def evaluate(plan):
        score = 0.
        result = []
        for pallet in plan:
            control.checkpoint()
            key = tuple(pallet)
            if key not in cache:
                cache[key] = bond_mixed(project, pallet, control)
            changed, quality = cache[key]
            result.append(changed)
            score += quality
        return result, score/max(1, len(plan))

    if not pallets:
        return pallets, rest
    best, quality = evaluate(pallets)
    deck = project.pallet
    side = min(deck.length_mm, deck.width_mm)
    if (project.optimization.allow_capacity_loss and deck.length_mm != deck.width_mm
            and side + 2*min(deck.max_overhang_mm, deck.overhang_y) > 0):
        smaller = replace(deck, length_mm=side, width_mm=side)
        trial, left = _pack_group(replace(project, pallet=smaller), control=control, template=())
        if not control.stop_reason and trial and all(a <= b for a, b in zip(left, rest)):
            dx, dy = (deck.length_mm-side)/2, (deck.width_mm-side)/2
            centered = [[replace(p, x=p.x+dx, y=p.y+dy) for p in pallet] for pallet in trial]
            candidate, value = evaluate(centered)
            offered = {pos.item for pallet in candidate for pos in pallet}
            if value > max(0., quality)+1e-9 and all(
                    pos.item in offered for pallet in best for pos in pallet):
                from optimization.mixed_support import MaterialSupport
                audit = MaterialSupport(project, control)
                if any(c and c[0]*100+1e-7 < project.optimization.minimum_support_percent
                       for c in map(audit.minimum, candidate)):
                    return best, rest
                return candidate, left
    return best, rest
