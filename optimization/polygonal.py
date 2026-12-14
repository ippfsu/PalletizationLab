"""One-layer DXF packing by repeated contact pairs and a rectangular baseline."""
from dataclasses import replace
from math import floor

from shapely import Polygon, STRtree, affinity, box

from geometry.orientation import orient
from optimization.rectangular import RectPlacement, optimize_rectangular
from optimization.search_control import SearchControl, SearchStopped


def _poses(geometry):
    poses = []
    for flipped in (False, True):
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


def _blocks(poses, width, height, control):
    """Align edges independently on X and Y, allowing overlap of bounding boxes."""
    for i, (a, p) in enumerate(poses):
        control.progress(65 + 30 * i // len(poses), "Совмещение выступов и вырезов")
        pair_area = 2*a.area
        for b, q in poses[i:]:
            aa, bb = _anchors(a), _anchors(b)
            xs = _offsets(aa, bb, 0, max(-q.length_mm, p.length_mm-width),
                          min(p.length_mm, width-q.length_mm))
            ys = _offsets(aa, bb, 1, max(-q.width_mm, p.width_mm-height),
                          min(p.width_mm, height-q.width_mm))
            for x in xs:
                for y in ys:
                    control.checkpoint()
                    w = max(p.length_mm, x + q.length_mm) - min(0, x)
                    h = max(p.width_mm, y + q.width_mm) - min(0, y)
                    if w*h < pair_area - 1e-8:
                        continue
                    nx, ny = floor(width / w), floor(height / h)
                    yield nx * ny * 2, (nx, ny, w, h, p, q, x, y, a, b)


def _repeat(block, control):
    nx, ny, w, h, p, q, x, y, a, b = block
    if not a.relate_pattern(affinity.translate(b, x, y), "F********"):
        return []
    items = []
    for j in range(ny):
        for i in range(nx):
            control.checkpoint()
            u, v = i*w - min(0, x), j*h - min(0, y)
            items.extend((replace(p, x_mm=u, y_mm=v), replace(q, x_mm=u+x, y_mm=v+y)))
    return items


def _measure(variant, geometry, limit, control):
    """Validate centred originals. Closed holes count only in the exclusion zone."""
    dx, dy = variant.display_offset()
    pallet = box(0, 0, variant.pallet_length_mm, variant.pallet_width_mm)
    envelope = box(-limit, -limit, variant.pallet_length_mm+limit, variant.pallet_width_mm+limit)
    profiles, zones, inside = {}, [], []
    for p in variant.placements:
        if control.cancelled:
            control.checkpoint()
        key = (90*p.rotated + 180*p.half_turned, p.flipped)
        if key not in profiles:
            profiles[key] = orient(geometry, *key)
        shape = affinity.translate(profiles[key], p.x_mm+dx, p.y_mm+dy)
        if not envelope.covers(shape):
            return None
        zones.append(Polygon(shape.exterior))
        inside.append(shape.intersection(pallet).area)
    tree = STRtree(zones)
    for i, zone in enumerate(zones):
        if control.cancelled:
            control.checkpoint()
        for j in tree.query(zone):
            if j < i and not zone.relate_pattern(zones[j], "F********"):
                return None
    measured = variant.display_metrics()
    return replace(measured, polygonal=True, fill_percent=100*sum(inside)/pallet.area,
                   minimum_support_percent=100*min(inside)/geometry.area,
                   overhang_area_mm2=max(0, len(zones)*geometry.area-sum(inside)))


def optimize_polygonal(*, geometry, control=None, **options):
    if not isinstance(geometry, Polygon) or not geometry.is_valid or geometry.area <= 0:
        raise ValueError("Для расчёта нужен корректный замкнутый DXF-контур.")
    control = control or SearchControl()
    limit = options.get("max_overhang_mm", 0)
    width = options["pallet_length_mm"] + 2*limit
    height = options["pallet_width_mm"] + 2*limit
    zone = Polygon(geometry.exterior)
    upper = floor(width*height / zone.area)
    if upper > 25000:
        raise ValueError("Проверьте единицы DXF и размеры пачки. Предел — 25 000 пачек.")
    x, y, X, Y = geometry.bounds
    options.update(bundle_length_mm=X-x, bundle_width_mm=Y-y, alternate_layers=False,
                   max_total_height_mm=min(options["max_total_height_mm"],
                                           options["base_height_mm"]+options["bundle_height_mm"]))
    variants = optimize_rectangular(control=control, **options)
    if not variants:
        return []
    template = replace(variants[0], layer_placements=[], name="По габаритам")
    baseline = _measure(template, geometry, limit, control)
    best = baseline
    try:
        if best is None or best.bundles_per_layer < upper:
            poses = [(s, p) for s, p in _poses(zone) if p.length_mm <= width and p.width_mm <= height]
            for count, block in _blocks(poses, width, height, control):
                if count <= (best.bundles_per_layer if best else 0) or count > upper:
                    continue
                items = _repeat(block, control)
                if not items:
                    continue
                candidate = _measure(replace(template, placements=items, name="По контуру"),
                                     geometry, limit, control)
                if candidate:
                    best = candidate
                    if count == upper:
                        break
    except SearchStopped:
        if control.cancelled:
            raise
    if best is None:
        return []
    results = [best]
    if baseline and best is not baseline:
        results.append(baseline)
    return results
