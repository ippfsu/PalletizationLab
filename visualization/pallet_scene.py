"""Prepare reusable bundle geometry and instance positions off the GUI thread."""

from dataclasses import dataclass

import numpy as np
from shapely import affinity

from visualization.polygon_mesh import polygon_prism_mesh_data


@dataclass(frozen=True)
class BundleInstances:
    origins: np.ndarray
    size: tuple[float, float, float] | None = None
    mesh: tuple | None = None


@dataclass(frozen=True)
class PalletScene:
    pallet_size: tuple[float, float, float]
    bundles_per_layer: int
    layers: int
    bundle_height_mm: float
    batches: tuple[BundleInstances, ...]
    caption: str = ""

    @property
    def bundle_count(self):
        return sum(len(batch.origins) for batch in self.batches)


def prepare_pallet_scene(variant, *, geometry=None, manual=False, control):
    caption = ""
    if geometry is not None:
        caption = ("Ручная схема DXF" if manual
                   else "Раскладка рассчитана по габаритным прямоугольникам DXF")
    control.progress(0, "Подготовка 3D-модели")
    dx, dy = (0, 0) if manual else variant.display_offset()
    layers = getattr(variant, "layer_placements", None)
    height = variant.bundle_height_mm
    base = variant.base_height_mm

    # Identical levels reuse their XY coordinates. Each rendered instance needs
    # only a translation; the mesh is shared by all bundles of that orientation.
    layer_cache = {}
    counts = {}
    for level in range(variant.layers):
        if level % 64 == 0:
            control.checkpoint()
        placements = layers[level] if layers else variant.placements
        key = id(placements)
        if key not in layer_cache:
            by_shape = {}
            for index, p in enumerate(placements):
                if index % 256 == 0:
                    control.checkpoint()
                shape = ((p.length_mm, p.width_mm, height) if geometry is None
                         else 90 * p.rotated + 180 * getattr(p, "half_turned", False))
                by_shape.setdefault(shape, []).append((p.x_mm + dx, p.y_mm + dy))
            layer_cache[key] = {shape: np.asarray(xy) for shape, xy in by_shape.items()}
        for shape, xy in layer_cache[key].items():
            counts[shape] = counts.get(shape, 0) + len(xy)

    origins = {shape: np.empty((count, 3), dtype=np.float64) for shape, count in counts.items()}
    offsets = dict.fromkeys(counts, 0)
    for level in range(variant.layers):
        control.checkpoint()
        if level % max(1, variant.layers // 70) == 0:
            control.progress(5 + level * 70 // variant.layers, "Размещение пачек в 3D")
        placements = layers[level] if layers else variant.placements
        for shape, xy in layer_cache[id(placements)].items():
            start = offsets[shape]
            end = start + len(xy)
            origins[shape][start:end, :2] = xy
            origins[shape][start:end, 2] = base + level * height
            offsets[shape] = end

    batches = []
    for shape, positions in origins.items():
        control.progress(80, "Подготовка геометрии пачек")
        if geometry is None:
            batches.append(BundleInstances(positions, size=shape))
            continue
        profile = affinity.rotate(geometry, shape, origin=(0, 0)) if shape else geometry
        x0, y0, _, _ = profile.bounds
        profile = affinity.translate(profile, -x0, -y0)
        mesh = polygon_prism_mesh_data(profile, 0, height, checkpoint=control.checkpoint)
        batches.append(BundleInstances(positions, mesh=mesh))
    control.progress(100, "3D-модель подготовлена")
    return PalletScene((variant.pallet_length_mm, variant.pallet_width_mm, base),
                       variant.bundles_per_layer, variant.layers, height, tuple(batches), caption)
