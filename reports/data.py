"""Immutable production report inputs. No Qt, rendering or packing calls."""
from collections import Counter
from dataclasses import dataclass

from shapely.geometry import Polygon

from geometry.dxf_importer import import_dxf
from models.manual_layer import ManualLayer
from optimization.box_order import shipment_types
from optimization.truck import LoadedPallet, TruckLayout


@dataclass(frozen=True, slots=True)
class Position:
    item: int  # zero-based project row
    x: float
    y: float
    z: float  # from floor, including pallet base
    angle: int
    flipped: bool
    height_mm: float


@dataclass(frozen=True)
class Part:
    item: int
    name: str
    length_mm: float
    width_mm: float
    height_mm: float
    per_bundle: int
    bundles: int
    boxes: int
    dxf_source: str | None
    candidate: int
    kit: int
    profile: Polygon | None = None
    rectangular: bool = False

    @property
    def short_boxes(self):
        return self.boxes % self.per_bundle


@dataclass(frozen=True)
class PalletData:
    project: str
    number: int
    base_mm: tuple[float, float, float]
    overhang_limit_mm: float
    parts: tuple[Part, ...]
    positions: tuple[Position, ...]
    width_overhang_mm: float | None = None
    height_limit_mm: float | None = None

    @property
    def boxes(self):
        return sum(part.boxes for part in self.parts)

    @property
    def levels(self):
        return tuple(sorted({p.z for p in self.positions}))

    @property
    def height_mm(self):
        return max((p.z + p.height_mm for p in self.positions), default=self.base_mm[2])


def _part(i, name, bundle, count, boxes, kit=0, *, profile=None, dimensions=None):
    length, width = dimensions or (bundle.box_length_mm, bundle.box_width_mm)
    if bundle.mode != "rectangular" and profile is None:
        if not bundle.dxf_source:
            raise ValueError(f"Нет контура DXF для позиции {i+1}.")
        candidates = import_dxf(bundle.dxf_source).candidates
        if not 0 <= bundle.dxf_candidate_index < len(candidates):
            raise ValueError(f"Контур DXF позиции {i+1} не найден.")
        profile = candidates[bundle.dxf_candidate_index].geometry
    if profile is not None:
        x, y, right, back = profile.bounds
        if abs(right-x-length) > 1e-6 or abs(back-y-width) > 1e-6:
            raise ValueError(f"Изменились габариты контура позиции {i+1}.")
    return Part(i, name, length, width, bundle.bundle_height_mm,
                bundle.boxes_per_bundle, count, boxes,
                bundle.dxf_source if bundle.mode != "rectangular" else None,
                bundle.dxf_candidate_index, kit, profile, bundle.mode == "rectangular")


def _pallet(project, number, parts, positions, *, mixed=False):
    p = project.group_pallet(project.order[parts[0].item].group) if mixed else project.pallet
    return PalletData(project.name, number, (p.length_mm, p.width_mm, p.base_height_mm),
                      p.max_overhang_mm, tuple(parts), tuple(positions), p.width_overhang_mm, p.max_total_height_mm)


def _angle(pos):
    return 90 * pos.rotated + 180 * pos.half_turned


def single_pallet(project, variant, *, boxes=None, number=1, geometry=None):
    """Use the same global orientation batch order as the 3D partial-layer cut."""
    bundle = project.bundle
    manual = isinstance(variant, ManualLayer)
    dx, dy = (0, 0) if manual else variant.display_offset()
    layers = variant.layer_placements or [variant.placements] * variant.layers
    capacity = sum(map(len, layers)) * variant.boxes_per_bundle
    boxes = capacity if boxes is None else boxes
    if not 0 < boxes <= capacity or bundle.boxes_per_bundle != variant.boxes_per_bundle:
        raise ValueError("Количество коробок не соответствует раскладке.")
    batches = {}
    positions = []
    left = boxes
    for level, layer in enumerate(layers):
        z = variant.base_height_mm + level * variant.bundle_height_mm
        groups = {}
        for pos in layer:
            key = ((_angle(pos), pos.flipped) if manual or bundle.mode != "rectangular"
                   else (pos.length_mm, pos.width_mm))
            groups.setdefault(batches.setdefault(key, len(batches)), []).append(pos)
        for group in sorted(groups):
            for pos in groups[group]:
                count = min(left, variant.boxes_per_bundle)
                height = variant.bundle_height_mm * count / variant.boxes_per_bundle
                positions.append(Position(0, pos.x_mm + dx, pos.y_mm + dy, z,
                                          _angle(pos), pos.flipped, height))
                left -= count
                if not left:
                    if manual:
                        geometry = variant.geometry
                        x, y, right, back = geometry.bounds
                        dimensions = right-x, back-y
                    else:
                        dimensions = variant.bundle_length_mm, variant.bundle_width_mm
                    part = _part(0, project.name, bundle, len(positions), boxes,
                                 profile=geometry, dimensions=dimensions)
                    return _pallet(project, number, [part], positions)


def mixed_composition(project, counts, previous):
    """An incomplete bundle is counted only on its actual order pallet."""
    def total(i, n):
        return project.order[i].boxes_for(n, project.auto_quantity)

    return {i: total(i, previous.get(i, 0) + count) - total(i, previous.get(i, 0))
            for i, count in counts.items()}


def mixed_pallets(project, pallets, *, selected=None):
    """Snapshot the actual heights assigned to individual placements in the mixed result."""
    previous = Counter()
    profiles = {}
    for number, pallet in enumerate(pallets, 1):
        counts = Counter(p.item for p in pallet)
        if selected is not None and number != selected:
            previous.update(counts)
            continue
        boxes = mixed_composition(project, counts, previous)
        parts = []
        for i in sorted(counts):
            row = project.order[i]
            part = _part(i, row.name, row.bundle, counts[i], boxes[i], row.kit,
                         profile=profiles.get(i))
            profiles[i] = part.profile
            parts.append(part)
        expected = Counter((part.item, part.short_boxes) for part in parts if part.short_boxes)
        if Counter((p.item, p.short_boxes) for p in pallet if p.short_boxes) != expected:
            raise ValueError(f"Паллета № {number}. Уточните место неполной пачки. Пересчитайте заказ.")
        positions = (Position(p.item, p.x, p.y, p.z, _angle(p), p.flipped,
                              project.order[p.item].bundle.height_for(p.short_boxes)) for p in pallet)
        yield _pallet(project, number, parts, positions, mixed=True)
        if selected is not None:
            return
        previous.update(counts)


@dataclass(frozen=True)
class TruckData:
    project: str
    dimensions_mm: tuple[float, float, float]
    gap_mm: float
    layout: TruckLayout
    labels: tuple[int, ...]
    sources: tuple[int, ...]
    loads: tuple[LoadedPallet, ...]
    remaining_boxes: int | None


def truck_data(name, dimensions, gap, result, *, pallet=None, pallets=None, loads=(), order=None):
    if order:
        labels, types = shipment_types(order, result)
        sources = range(len(types))
    else:
        labels, sources = group_pallets(result, pallets, loads)
        types = [loads[i] if loads else pallet for i in sources]
    if sum(types[i].boxes for i in labels) != result.boxes:
        raise ValueError("Состав загрузки не совпадает с количеством коробок.")
    remaining = order.quantity - result.boxes if order and order.quantity else None
    return TruckData(name, tuple(dimensions), gap, result, tuple(labels), tuple(sources),
                     tuple(types), remaining)


def group_pallets(result, pallets=None, loads=None):
    """Map truck slots to types. Truck rotation does not change the cargo."""
    indices = {}
    representatives = []
    labels = []
    for slot in range(len(result.placements)):
        source = result.numbers[slot]-1 if result.numbers else 0
        key = ()
        if pallets is not None:
            key = tuple(sorted((p.item, p.x, p.y, p.z, p.rotated, p.half_turned, p.flipped, p.short_boxes)
                               for p in pallets[source]))
        if loads:
            key = (key, loads[source].boxes)
        if key not in indices:
            indices[key] = len(representatives)
            representatives.append(source)
        labels.append(indices[key])
    return labels, representatives
