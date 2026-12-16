"""Coordinates and validation of one repeatable DXF layer."""

from dataclasses import dataclass
from math import floor, isfinite

from shapely import affinity, union_all
from geometry.orientation import orient
from geometry.manual_validation import Body, validate
from shapely.geometry import box


@dataclass(frozen=True)
class PlanPosition:
    x_mm: float
    y_mm: float
    rotated: bool = False

    def __post_init__(self):
        if not isinstance(self.rotated, bool) or not all(
            isinstance(value, (int, float)) and isfinite(value) for value in (self.x_mm, self.y_mm)
        ):
            raise ValueError("Некорректные координаты или поворот пачки.")


@dataclass(frozen=True)
class ManualPlacement(PlanPosition):
    half_turned: bool = False
    flipped: bool = False

    def __post_init__(self):
        super().__post_init__()
        if not isinstance(self.half_turned, bool) or not isinstance(self.flipped, bool):
            raise ValueError("Некорректная ориентация пачки.")


class ManualLayer:
    def __init__(self, geometry, pallet, bundle, placements):
        self.pallet_length_mm = pallet.length_mm
        self.pallet_width_mm = pallet.width_mm
        self.limit = pallet.max_total_height_mm
        self.base_height_mm = pallet.base_height_mm
        self.bundle_height_mm = bundle.bundle_height_mm
        self.boxes_per_bundle = bundle.boxes_per_bundle
        self.fitting_layers = floor((pallet.max_total_height_mm - self.base_height_mm + 1e-9)
                                    / self.bundle_height_mm) if self.bundle_height_mm > 0 else 0
        self.geometry = geometry
        self.bundle = bundle
        self.shapes = {}
        self.placements = list(placements)
        self.pallet = box(0, 0, pallet.length_mm, pallet.width_mm)
        limit = pallet.max_overhang_mm
        self.envelope = box(-limit, -limit, pallet.length_mm + limit, pallet.width_mm + limit)

    def profile(self, placement):
        key = 90 * placement.rotated + 180 * placement.half_turned, placement.flipped
        if key not in self.shapes:
            self.shapes[key] = orient(self.geometry, *key)
        return affinity.translate(self.shapes[key], placement.x_mm, placement.y_mm)

    def can_flip(self, piece):
        return self.bundle.mirror_enabled

    def validate(self):
        z = self.base_height_mm
        bodies = [Body((z, i), z + self.bundle_height_mm, self.profile(p))
                  for i, p in enumerate(self.placements)]
        return validate(bodies, self.envelope, z, self.limit, 0)

    def warnings(self):
        return self.validate().message()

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
