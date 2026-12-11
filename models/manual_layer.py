"""Coordinates and validation of one repeatable DXF layer."""

from dataclasses import dataclass
from math import floor, isfinite

from shapely import affinity, union_all
from shapely.geometry import box


@dataclass(frozen=True)
class ManualPlacement:
    x_mm: float
    y_mm: float
    rotated: bool = False

    def __post_init__(self):
        if not isinstance(self.rotated, bool) or not all(
            isinstance(value, (int, float)) and isfinite(value) for value in (self.x_mm, self.y_mm)
        ):
            raise ValueError("Некорректные координаты или поворот пачки.")


class ManualLayer:
    def __init__(self, geometry, pallet, bundle, placements):
        self.pallet_length_mm = pallet.length_mm
        self.pallet_width_mm = pallet.width_mm
        self.base_height_mm = pallet.base_height_mm
        self.bundle_height_mm = bundle.bundle_height_mm
        self.boxes_per_bundle = bundle.boxes_per_bundle
        self.fitting_layers = floor((pallet.max_total_height_mm - self.base_height_mm + 1e-9)
                                    / self.bundle_height_mm) if self.bundle_height_mm > 0 else 0
        self.geometry = geometry
        self.placements = list(placements)
        self.pallet = box(0, 0, pallet.length_mm, pallet.width_mm)
        limit = pallet.max_overhang_mm
        self.envelope = box(-limit, -limit, pallet.length_mm + limit, pallet.width_mm + limit)

    def profile(self, placement):
        shape = self.geometry
        if placement.rotated:
            shape = affinity.rotate(shape, 90, origin=(0, 0))
        min_x, min_y, _, _ = shape.bounds
        return affinity.translate(shape, placement.x_mm - min_x, placement.y_mm - min_y)

    def warnings(self):
        profiles = [self.profile(p) for p in self.placements]
        envelope = self.envelope.buffer(1e-8, join_style="mitre")
        messages = []
        outside = [str(i + 1) for i, shape in enumerate(profiles) if not envelope.covers(shape)]
        if outside:
            messages.append(f"За рабочей областью: пачки {', '.join(outside)}.")
        if any(shape.intersection(other).area > 1e-8
               for index, shape in enumerate(profiles) for other in profiles[:index]):
            messages.append("Контуры пачек пересекаются.")
        if profiles and self.fitting_layers < 1:
            messages.append("Один слой превышает предел высоты.")
        return " ".join(messages)

    @property
    def layers(self):
        return max(1, self.fitting_layers) if self.placements else max(0, self.fitting_layers)

    @property
    def bundles_per_layer(self):
        return len(self.placements)

    @property
    def total_bundles(self):
        return self.layers * self.bundles_per_layer

    def summary(self):
        profiles = [self.profile(p) for p in self.placements]
        contact = [shape.intersection(self.pallet).area for shape in profiles]
        footprint = union_all(profiles)
        inside = footprint.intersection(self.pallet).area
        outside = footprint.difference(self.pallet).area
        edges = [0.0] * 4
        for shape in profiles:
            x0, y0, x1, y1 = shape.bounds
            for index, edge in enumerate((-x0, x1 - self.pallet_length_mm, -y0, y1 - self.pallet_width_mm)):
                edges[index] = max(edges[index], edge)
        support = min((100 * area / shape.area for shape, area in zip(profiles, contact)), default=0)
        return 100 * inside / self.pallet.area, edges, max(0, outside), support
