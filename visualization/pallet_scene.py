"""Prepare reusable bundle geometry and instance positions off the GUI thread."""

from dataclasses import dataclass

import numpy as np

from geometry.orientation import orient
from visualization.polygon_mesh import polygon_prism_mesh_data


@dataclass(frozen=True)
class BundleInstances:
    origins: np.ndarray
    size: tuple[float, float, float] | None = None
    mesh: tuple | None = None
    color: str = "#d5dce3"


@dataclass(frozen=True)
class PalletScene:
    pallet_size: tuple[float, float, float]
    bundles_per_layer: int
    layers: int
    bundle_height_mm: float
    batches: tuple[BundleInstances, ...]
    caption: str = ""
    elevations: tuple = ()

    @property
    def bundle_count(self):
        return sum(len(batch.origins) for batch in self.batches)


def prepare_pallet_scene(variant, *, geometry=None, manual=False, control):
    caption = ""
    if geometry is not None:
        caption = (f"DXF · {variant.stack_note}" if getattr(variant, "stack_note", "")
                   else "DXF по контуру · один слой" if getattr(variant, "polygonal", False)
                   else "Ручная схема" if manual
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
                         else (90 * p.rotated + 180 * getattr(p, "half_turned", False),
                               getattr(p, "flipped", False)))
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
        profile = orient(geometry, *shape)
        if manual and variant.rectangular:
            _, _, x, y = profile.bounds
            batches.append(BundleInstances(positions, size=(x, y, height)))
            continue
        mesh = polygon_prism_mesh_data(profile, 0, height, checkpoint=control.checkpoint)
        batches.append(BundleInstances(positions, mesh=mesh))
    control.progress(100, "3D-модель подготовлена")
    return PalletScene((variant.pallet_length_mm, variant.pallet_width_mm, base),
                       variant.bundles_per_layer, variant.layers, height, tuple(batches), caption)


def mixed_color(index):
    palette = ("#89a8bf", "#cca27d", "#93b29e", "#b39dbc",
               "#c78983", "#81afb0", "#c5b77f", "#929ac0")
    if index < len(palette):
        return palette[index]
    from colorsys import hsv_to_rgb
    rgb = hsv_to_rgb((0.55 + index * 0.618034) % 1, 0.28, 0.78)
    return "#" + "".join(f"{round(c*255):02x}" for c in rgb)


def mixed_scene(project, placements, *, control):
    from geometry.dxf_importer import import_dxf

    p = project.pallet
    groups = {}
    for n, pos in enumerate(placements):
        if n % 256 == 0:
            control.checkpoint()
        groups.setdefault((pos.item, pos.rotated, pos.half_turned, pos.flipped, pos.short_boxes), []).append((pos.x, pos.y, pos.z))
    batches = []
    for n, ((i, rotated, half_turned, flipped, short), points) in enumerate(groups.items()):
        control.progress(n*100//len(groups), "Подготовка смешанного груза")
        b = project.order[i].bundle
        xy = b.box_length_mm, b.box_width_mm
        origins = np.asarray(sorted(points, key=lambda pt: pt[2]), dtype=float)
        if b.mode == "rectangular":
            size = (*(xy[::-1] if rotated else xy), b.height_for(short))
            batch = BundleInstances(origins, size=size, color=mixed_color(i))
        else:
            candidate = import_dxf(b.dxf_source).candidates[b.dxf_candidate_index]
            if not np.allclose(xy, (candidate.length_mm, candidate.width_mm), rtol=0, atol=1e-6):
                raise ValueError(f"Изменились габариты DXF для {project.order[i].name}")
            shape = orient(candidate.geometry, 90 * rotated + 180 * half_turned, flipped)
            mesh = polygon_prism_mesh_data(shape, 0,
                                           b.height_for(short), checkpoint=control.checkpoint)
            batch = BundleInstances(origins, mesh=mesh, color=mixed_color(i))
        batches.append(batch)
    levels = tuple(sorted({pos.z for pos in placements}))
    return PalletScene((p.length_mm, p.width_mm, p.base_height_mm), 0, len(levels), 0,
                       tuple(batches), elevations=levels)
