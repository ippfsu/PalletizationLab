"""Build the actual last pallet from a uniform, fully populated template."""
from dataclasses import replace

from visualization.pallet_scene import BundleInstances


def order_scene(scene, boxes, order):
    """Use the same layer capacities for the preview and truck thumbnails."""
    return trim_scene(scene, boxes, order.per_bundle, order.layer_sizes)


def trim_scene(scene, boxes, per_bundle, layer_sizes=()):
    if boxes == scene.bundle_count * per_bundle:
        return scene
    if not 0 < boxes <= scene.bundle_count * per_bundle:
        raise ValueError("Количество коробок вне вместимости паллеты.")
    complete, remainder = divmod(boxes, per_bundle)
    # Origin arrays are ordered by elevation inside each orientation batch.
    # Consume lower levels first, so a partial bundle is always on top.
    n = complete + bool(remainder)
    if layer_sizes:
        left = complete
        for layers, count in enumerate(layer_sizes, 1):
            if left + bool(remainder) <= count:
                break
            left -= count
    else:
        layers = (n + scene.bundles_per_layer - 1) // scene.bundles_per_layer
        left = complete - (layers - 1)*scene.bundles_per_layer
    top = scene.pallet_size[2] + (layers - 1) * scene.bundle_height_mm
    batches = []
    for batch in scene.batches:
        z = batch.origins[:, 2]
        start = z.searchsorted(top)
        end = z.searchsorted(top, side="right")
        take = min(left, end - start)
        left -= take
        stop = start + take
        if stop:
            batches.append(replace(batch, origins=batch.origins[:stop]))
        if remainder and not left and stop < end:
            height = scene.bundle_height_mm * remainder / per_bundle
            origins = batch.origins[stop:stop+1]
            if batch.size:
                partial = BundleInstances(origins, size=(*batch.size[:2], height), color=batch.color)
            else:
                points, faces, lines = batch.mesh
                vertices = [(x, y, height if z else 0.0) for x, y, z in points]
                partial = BundleInstances(origins, mesh=(vertices, faces, lines), color=batch.color)
            batches.append(partial)
            remainder = 0
    return replace(scene, layers=layers, batches=tuple(batches), caption=f"Коробок на паллете · {boxes}")
