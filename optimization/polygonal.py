"""One-layer DXF packing by contact pairs, mixed strips and free-region filling."""
from dataclasses import replace
from itertools import chain
from math import floor

import numpy as np
import shapely as sh
from shapely import Polygon, STRtree, affinity, box, get_parts, prepare, union_all

from geometry.manual_contact import first_contact
from geometry.pallet_bounds import working_size
from geometry.orientation import orient
from optimization.rectangular import RectPlacement, _half_turn_layer, optimize_rectangular
from optimization.nfp import contacts
from optimization.strips import Block, pack_strips
from optimization.search_control import SearchControl, SearchStopped


def _poses(geometry, mirror_enabled=True):
    poses = []
    for flipped in ((False, True) if mirror_enabled else (False,)):
        for angle in range(0, 360, 90):
            shape = orient(geometry, angle, flipped)
            if any(shape.equals(other) for other, _ in poses):
                continue
            _, _, w, h = shape.bounds
            poses.append((shape, RectPlacement(0, 0, w, h, bool(angle % 180),
                                                angle >= 180, flipped)))
    return poses


def _anchors(shape):
    # Bound the search on densely tessellated arcs. Only proposals are sampled.
    vertices = list(shape.exterior.coords)[:-1]
    if len(vertices) > 20:
        vertices = [vertices[i * len(vertices) // 20] for i in range(20)]
    return [(0, 0), shape.bounds[2:], *vertices]


def _offsets(a, b, axis, low, high):
    values = {i[axis] - j[axis] for i in a for j in b}
    return sorted((v for v in values if low <= v <= high), key=lambda v: (abs(v), v))


def _blocks(poses, width, height, control, target):
    """Align edges independently on X and Y, allowing overlap of bounding boxes."""
    anchors = [_anchors(a) for a, _ in poses]
    for i, (a, p) in enumerate(poses):
        control.progress(65 + 20 * i // len(poses), "Совмещение выступов и вырезов")
        pair_area = 2*a.area
        for j, (b, q) in enumerate(poses[i:], i):
            aa, bb = anchors[i], anchors[j]
            xs = _offsets(aa, bb, 0, max(-q.length_mm, p.length_mm-width),
                          min(p.length_mm, width-q.length_mm))
            ys = _offsets(aa, bb, 1, max(-q.width_mm, p.width_mm-height),
                          min(p.width_mm, height-q.width_mm))
            # Filter the product of offsets in bulk, especially for curved DXF.
            xs, ys = np.asarray(xs), np.asarray(ys)
            ws = np.maximum(p.length_mm, xs + q.length_mm) - np.minimum(0, xs)
            hs = np.maximum(p.width_mm, ys + q.width_mm) - np.minimum(0, ys)
            counts = 2 * np.outer(np.floor(width/ws), np.floor(height/hs))
            areas = np.outer(ws, hs)
            valid = (areas >= pair_area - 1e-8) & (counts > 0)
            # On dense profiles, also try direct vertex contacts for mixed rows.
            # The full product is retained for any improving periodic grid.
            dense = len(xs)*len(ys) > 1024
            if dense:
                xi = {value: k for k, value in enumerate(xs)}
                yi = {value: k for k, value in enumerate(ys)}
                contacts = np.zeros_like(valid)
                for u in aa:
                    for v in bb:
                        m, n = xi.get(u[0]-v[0]), yi.get(u[1]-v[1])
                        if m is not None and n is not None:
                            contacts[m, n] = True
                valid &= (counts > target) | contacts
            for m, n in zip(*np.nonzero(valid)):
                control.checkpoint()
                yield (int(counts[m, n]), float(ws[m]), float(hs[n]), p, q,
                       float(xs[m]), float(ys[n]), a, b)


def _grid(block, width, height, control):
    items = []
    for j in range(floor(height / block.height)):
        control.checkpoint()
        for i in range(floor(width / block.width)):
            items.extend(replace(p, x_mm=i*block.width+p.x_mm, y_mm=j*block.height+p.y_mm)
                         for p in block.items)
    return items


def _interlocked_rows(zone, blocks, width, height, target, control):
    """Allow adjacent pair envelopes to overlap along one repeat axis."""
    for block in blocks:
        control.checkpoint()
        parts = [affinity.translate(orient(zone, 90*p.rotated + 180*p.half_turned, p.flipped),
                                    p.x_mm, p.y_mm) for p in block.items]
        outline = union_all(parts)
        points = [pt for part in parts for pt in _anchors(part)]
        for axis, (span, depth, length, transverse) in enumerate((
                (width, height, block.width, block.height),
                (height, width, block.height, block.width))):
            rows = floor(depth / transverse)
            if not rows or span <= length:
                continue
            # Area bounds the pitch of a periodic strip. At half length
            # only immediate neighbours can overlap.
            low = max(length / 2, outline.area / transverse - 1e-8)
            for pitch in _offsets(points, points, axis, low, min(length, span-length)):
                control.checkpoint()
                copies = 1 + floor((span-length) / pitch)
                count = 2 * copies * rows
                if count < target:
                    break
                dx, dy = (0, pitch) if axis else (pitch, 0)
                if not outline.relate_pattern(affinity.translate(outline, dx, dy), "F********"):
                    continue
                items = []
                for j in range(rows):
                    control.checkpoint()
                    for i in range(copies):
                        x, y = (j*transverse, i*pitch) if axis else (i*pitch, j*transverse)
                        items.extend(replace(p, x_mm=x+p.x_mm, y_mm=y+p.y_mm)
                                     for p in block.items)
                yield "Вложенные пары", items
                target = count
                break


def _layouts(zone, poses, width, height, target, control):
    # A smaller pair can replace a larger pair anywhere inside a rectangular strip.
    pairs = {}
    proposals = chain(_blocks(poses, width, height, control, max(target, 2)),
                      contacts(zone, poses, width, height, control))
    for count, w, h, p, q, x, y, a, b in proposals:
        if any(u <= w and v <= h for u, v in pairs):
            continue
        shifted = affinity.translate(b, x, y)
        if not a.relate_pattern(shifted, "F********") and a.intersection(shifted).area > 1e-8:
            continue
        block = Block(w, h, (replace(p, x_mm=max(0, -x), y_mm=max(0, -y)),
                             replace(q, x_mm=max(0, x), y_mm=max(0, y))))
        pairs = {(u, v): k for (u, v), k in pairs.items() if u < w or v < h}
        pairs[w, h] = block
        if count > target or count == target > 2:
            yield "По контуру", _grid(block, width, height, control)
            target = count
    yield from _interlocked_rows(zone, pairs.values(), width, height, target, control)
    if target <= 2:
        for block in sorted(pairs.values(), key=lambda b: b.width*b.height):
            yield "Компактная пара", list(block.items)
    singles = {(p.length_mm, p.width_mm): Block(p.length_mm, p.width_mm, (p,))
               for _, p in poses}
    blocks = [*singles.values(), *pairs.values()]
    for vertical in (False, True):
        control.progress(86 + 5*vertical, "Заполнение свободных полос")
        yield ("По столбцам" if vertical else "По рядам",
               pack_strips(blocks, width, height, vertical, control))


def _fill(placements, poses, zone, width, height, upper, control):
    """Fit singles in connected free regions, including open recesses of pairs."""
    # Normalize the layout to the envelope corner so opposing margins combine.
    left = min(p.x_mm for p in placements)
    bottom = min(p.y_mm for p in placements)
    items = [replace(p, x_mm=p.x_mm-left, y_mm=p.y_mm-bottom) for p in placements]
    profiles = {}
    occupied = []
    for p in items:
        control.checkpoint()
        key = (90*p.rotated + 180*p.half_turned, p.flipped)
        if key not in profiles:
            profiles[key] = orient(zone, *key)
        occupied.append(affinity.translate(profiles[key], p.x_mm, p.y_mm))
    # Batch unions keep cancellation responsive on large pallets.
    while len(occupied) > 1:
        merged = []
        for i in range(0, len(occupied), 64):
            control.checkpoint()
            merged.append(union_all(occupied[i:i+64]))
        occupied = merged
    free = box(0, 0, width, height).difference(occupied[0])
    pending = list(get_parts(free))
    anchors = [(_anchors(s), s, p) for s, p in poses]
    while pending and len(items) < upper:
        control.checkpoint()
        region = pending.pop()
        if region.area < zone.area - 1e-8:
            continue
        x0, y0, x1, y1 = region.bounds
        points = _anchors(region)[2:]
        points.extend([(x0, y0), (x1, y1), (x0, y1), (x1, y0)])
        prepare(region)
        for vertices, shape, p in anchors:
            if x1-x0 < p.length_mm or y1-y0 < p.width_mm:
                continue
            shifts = {(u-x, v-y) for u, v in points for x, y in vertices
                      if x0 <= u-x <= x1-p.length_mm and y0 <= v-y <= y1-p.width_mm}
            for dx, dy in sorted(shifts, key=lambda t: (t[1], t[0])):
                control.checkpoint()
                candidate = affinity.translate(shape, dx, dy)
                if region.covers(candidate):
                    items.append(replace(p, x_mm=dx, y_mm=dy))
                    pending.extend(get_parts(region.difference(candidate)))
                    break
            else:
                continue
            break
    return items


def _measure(variant, geometry, limit, control):
    """Validate centred originals. Closed holes count only in the exclusion zone."""
    dx, dy = variant.display_offset()
    pallet = box(0, 0, variant.pallet_length_mm, variant.pallet_width_mm)
    mx, my = limit
    envelope = box(-mx, -my, variant.pallet_length_mm+mx, variant.pallet_width_mm+my)
    profiles, zones, inside = {}, [], []
    for p in variant.placements:
        if control.cancelled:
            control.checkpoint()
        key = (90*p.rotated + 180*p.half_turned, p.flipped)
        if key not in profiles:
            profiles[key] = orient(geometry, *key)
        shape = affinity.translate(profiles[key], p.x_mm+dx, p.y_mm+dy)
        if not envelope.covers(shape) and not envelope.buffer(1e-8, join_style="mitre").covers(shape):
            return None
        zones.append(Polygon(shape.exterior))
        inside.append(shape.intersection(pallet).area)
    tree = STRtree(zones)
    for i, zone in enumerate(zones):
        if control.cancelled:
            control.checkpoint()
        for j in tree.query(zone):
            if j < i and not zone.relate_pattern(zones[j], "F********"):
                # Ignore only floating point slivers at coincident edges.
                overlap = zone.intersection(zones[j])
                if overlap.area > 1e-8 and not overlap.buffer(-1e-8).is_empty:
                    return None
    measured = variant.display_metrics()
    return replace(measured, polygonal=True, fill_percent=100*sum(inside)/pallet.area,
                   minimum_support_percent=100*min(inside)/geometry.area,
                   overhang_area_mm2=max(0, len(zones)*geometry.area-sum(inside)))


def _footprint(items):
    return ((max(p.right for p in items) - min(p.x_mm for p in items)) *
            (max(p.top for p in items) - min(p.y_mm for p in items)))


def _close_groups(items, zone, control):
    """Slide two separated groups together, also testing in-plane half-turns."""
    envelope = box(min(p.x_mm for p in items), min(p.y_mm for p in items),
                   max(p.right for p in items), max(p.top for p in items))
    cache = {}

    def profile(p):
        key = (90*p.rotated + 180*p.half_turned, p.flipped)
        if key not in cache:
            cache[key] = orient(zone, *key)
        return affinity.translate(cache[key], p.x_mm, p.y_mm)

    for axis in (0, 1):
        control.checkpoint()
        spans = [(p.y_mm, p.top) if axis else (p.x_mm, p.right) for p in items]
        order = sorted(range(len(items)), key=lambda i: spans[i][0])
        # Prefer the widest empty strip, breaking ties near the middle.
        edge = spans[order[0]][1]
        cuts = []
        for k, i in enumerate(order[1:], 1):
            start, end = spans[i]
            if start >= edge:
                cuts.append((start-edge, -abs(2*k-len(items)), k))
            edge = max(edge, end)
        if not cuts:
            continue
        gap, _, split = max(cuts)
        fixed = [items[i] for i in order[:split]]
        moving = [items[i] for i in order[split:]]
        dx, dy = (0, -1) if axis else (-1, 0)

        def joined(left, right, distance):
            result = list(items)
            for i, p in zip(order, left):
                result[i] = p
            for i, p in zip(order[split:], right):
                result[i] = replace(p, x_mm=p.x_mm+distance*dx, y_mm=p.y_mm+distance*dy)
            return result

        # A clear strip can always be removed. Bound the more expensive
        # edge comparisons on dense DXF and large layers.
        if gap > 1e-8:
            yield joined(fixed, moving, gap)
        if len(items) > 96 or len(zone.exterior.coords) > 180:
            continue
        moving_options = (moving, _half_turn_layer(moving))
        for left in (fixed, _half_turn_layer(fixed)):
            obstacles = [profile(p) for p in left]
            for right in moving_options:
                distance = float("inf")
                for p in right:
                    control.checkpoint()
                    distance = min(distance, first_contact(profile(p), obstacles, envelope, dx, dy))
                    if distance <= gap + 1e-8:
                        break
                if distance > gap + 1e-8:
                    yield joined(left, right, distance)


def optimize_polygonal(*, geometry, control=None, mirror_enabled=True, **options):
    if not isinstance(geometry, Polygon) or not geometry.is_valid or geometry.area <= 0:
        raise ValueError("Для расчёта нужен корректный замкнутый DXF-контур.")
    control = control or SearchControl()
    limit = options.get("max_overhang_mm", 0)
    y_limit = options.get("width_overhang_mm")
    limit = (limit, limit if y_limit is None else y_limit)
    width, height = working_size(options["pallet_length_mm"], options["pallet_width_mm"], *limit)
    # Remove DXF origin noise on a working copy only.
    local = orient(geometry, 0)
    snapped = sh.transform(local, lambda xy: np.round(xy, 8))
    if snapped.is_valid and not snapped.is_empty and snapped.area > 0:
        local = snapped
    zone = Polygon(local.exterior)
    upper = floor(width*height / zone.area)
    if upper > 25000:
        raise ValueError("Проверьте единицы DXF и размеры пачки. Предел — 25 000 пачек.")
    x, y, X, Y = local.bounds
    options.update(bundle_length_mm=X-x, bundle_width_mm=Y-y, alternate_layers=False,
                   max_total_height_mm=min(options["max_total_height_mm"],
                                           options["base_height_mm"]+options["bundle_height_mm"]))
    variants = optimize_rectangular(control=control, **options)
    if not variants:
        return []
    template = replace(variants[0], layer_placements=[], name="По габаритам")
    baseline = _measure(template, geometry, limit, control)
    compact = None
    previous = None
    best = baseline
    try:
        if best is None or best.bundles_per_layer < upper or upper == 2:
            poses = [(s, p) for s, p in _poses(zone, mirror_enabled) if p.length_mm <= width and p.width_mm <= height]
            target = best.bundles_per_layer if best else 0
            for name, items in _layouts(zone, poses, width, height, target, control):
                tighter = (best and len(items) == best.bundles_per_layer and
                           _footprint(items) < _footprint((compact or best).placements) - 1e-7)
                if not items or len(items) > upper or (best and len(items) <= best.bundles_per_layer and not tighter):
                    continue
                candidate = _measure(replace(template, placements=items, name=name),
                                     geometry, limit, control)
                if candidate:
                    if tighter:
                        if candidate.max_overhang_mm <= best.max_overhang_mm + 1e-8:
                            compact = candidate
                        continue
                    if best and best is not baseline and best.name != name:
                        previous = best
                    best, compact = candidate, None
            if best and best.bundles_per_layer < upper and poses:
                control.progress(95, "Проверка свободных участков")
                items = _fill(best.placements, poses, zone, width, height, upper, control)
                if len(items) > best.bundles_per_layer:
                    candidate = _measure(replace(template, placements=items, name="С дозаполнением"),
                                         geometry, limit, control)
                    if candidate:
                        previous = best if best is not baseline else None
                        best, compact = candidate, None
        source = compact or best
        if (source and source.bundles_per_layer >= 4
                and source.footprint_area > len(source.placements)*zone.area + 1e-7):
            control.progress(95, "Сближение групп по контуру")
            for items in _close_groups(source.placements, zone, control):
                current = compact or best
                if _footprint(items) >= current.footprint_area - 1e-7:
                    continue
                candidate = _measure(replace(template, placements=items, name="Сближенные группы"),
                                     geometry, limit, control)
                if (candidate and candidate.max_overhang_mm <= current.max_overhang_mm + 1e-8
                        and candidate.overhang_area_mm2 <= current.overhang_area_mm2 + 1e-7
                        and candidate.minimum_support_percent >= current.minimum_support_percent - 1e-8):
                    compact = candidate
    except SearchStopped:
        if control.cancelled:
            raise
    if best is None:
        return []
    if compact:
        best = compact
    results = [best]
    if previous:
        results.append(previous)
    if baseline and best is not baseline:
        results.append(baseline)
    return results[:options.get("max_variants", 3)]
