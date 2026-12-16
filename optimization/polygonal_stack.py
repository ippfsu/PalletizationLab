"""Repeat a verified DXF layer, optionally alternating with its half-turn."""
from dataclasses import replace
from math import floor

from shapely import STRtree, affinity

from geometry.orientation import orient
from optimization.polygonal import optimize_polygonal
from optimization.rectangular import _half_turn_layer
from optimization.search_control import SearchControl, SearchStopped


def _profiles(geometry, placements, control):
    cache = {}
    result = []
    for p in placements:
        control.checkpoint()
        key = (90*p.rotated + 180*p.half_turned, p.flipped)
        if key not in cache:
            cache[key] = orient(geometry, *key)
        result.append(affinity.translate(cache[key], p.x_mm, p.y_mm))
    return result


def _support(a, b, control):
    """Both layers are internally disjoint. Each intersection contributes once to each side."""
    tree = STRtree(a)
    on_b = [0.0] * len(a)
    on_a = [0.0] * len(b)
    identical = True
    for j, upper in enumerate(b):
        control.checkpoint()
        same = False
        for i in tree.query(upper):
            area = upper.intersection(a[i]).area
            on_a[j] += area
            on_b[i] += area
            if abs(area-upper.area) <= upper.area*1e-10:
                same = True
        identical &= same
    minimum = min(min(contact/p.area for contact, p in zip(on_a, b)),
                  min(contact/p.area for contact, p in zip(on_b, a)))
    return min(100.0, minimum*100), identical


def optimize_polygonal_stack(*, geometry, control=None, alternate_layers=True,
                             minimum_support_percent=95.0, layer_mode="auto", allow_capacity_loss=False, **options):
    alternate_layers = layer_mode == "bond" or (layer_mode == "auto" and alternate_layers)
    control = control or SearchControl()
    if not 0 <= minimum_support_percent <= 100:
        raise ValueError("Минимальная опора должна быть от 0 до 100 %.")
    variants = optimize_polygonal(geometry=geometry, control=control, **options)
    if not variants:
        return []
    base = options["base_height_mm"]
    height = options["bundle_height_mm"]
    count = floor((options["max_total_height_mm"] - base + 1e-9) / height)
    if count <= 1:
        return variants
    threshold = max(50.0, minimum_support_percent)
    results = []
    for index, variant in enumerate(variants):
        first = variant.placements
        second = first
        support = 100.0
        note = "Одинаковые слои"
        if alternate_layers:
            try:
                control.progress(96 + index*3//len(variants), "Проверка опоры слоёв DXF")
                # Rotation around the shared bounds preserves centred overhang,
                # occupied area and all within-layer non-intersection constraints.
                turned = _half_turn_layer(first)
                actual, same = _support(_profiles(geometry, first, control),
                                        _profiles(geometry, turned, control), control)
                if same:
                    note = "После поворота пачки совпадают"
                elif actual + 1e-8 < threshold:
                    note = f"Повтор A. Опора при повороте {actual:.2f} % ниже {threshold:g} %"
                else:
                    second = turned
                    support = actual
                    note = "A/B · поворот 180°"
            except SearchStopped:
                if control.cancelled:
                    raise
                note = "Повтор A по лимиту времени"
        cycle = [first, second]
        results.append(replace(variant, layers=count, total_height_mm=base + count*height,
                               layer_placements=[cycle[i % 2] for i in range(count)],
                               alternating_used=second is not first,
                               pallet_support_percent=variant.minimum_support_percent,
                               minimum_support_percent=support, stack_note=note))
    if alternate_layers and (layer_mode == "bond" or allow_capacity_loss):
        from optimization.bonding import rank_layers
        return rank_layers(results, geometry, threshold, allow_capacity_loss, control)
    return results
