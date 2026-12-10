"""Coordinates and validation of one repeatable DXF layer."""

from dataclasses import dataclass
from math import floor, isfinite

from shapely import affinity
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
        self.layers = floor((pallet.max_total_height_mm - self.base_height_mm + 1e-9)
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

    def placement_error(self, placement, skip=None):
        shape = self.profile(placement)
        if not self.envelope.buffer(1e-8, join_style="mitre").covers(shape):
            return "Пачка выходит за разрешённый свес паллеты."
        for index, other in enumerate(self.placements):
            if index != skip and shape.intersection(self.profile(other)).area > 1e-8:
                return "Пачка пересекается с соседней пачкой."
        return ""

    def layer_error(self):
        if self.placements and self.layers < 1:
            return "Пачка не помещается по высоте."
        for index, placement in enumerate(self.placements):
            error = self.placement_error(placement, index)
            if error:
                return f"Пачка {index + 1}. {error}"
        return ""

    @property
    def bundles_per_layer(self):
        return len(self.placements)

    @property
    def total_bundles(self):
        return self.layers * self.bundles_per_layer

    def summary(self):
        profiles = [self.profile(p) for p in self.placements]
        contact = [shape.intersection(self.pallet).area for shape in profiles]
        outside = sum(shape.area - area for shape, area in zip(profiles, contact))
        edges = [0.0] * 4
        for shape in profiles:
            x0, y0, x1, y1 = shape.bounds
            for index, edge in enumerate((-x0, x1 - self.pallet_length_mm, -y0, y1 - self.pallet_width_mm)):
                edges[index] = max(edges[index], edge)
        support = min((100 * area / shape.area for shape, area in zip(profiles, contact)), default=0)
        return 100 * sum(contact) / self.pallet.area, edges, max(0, outside), support
