"""Repeatable and independently edited levels of a single product."""

from dataclasses import dataclass
from math import floor, isfinite

from shapely import affinity, union_all
from geometry.pallet_bounds import working_size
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
    def __init__(self, geometry, pallet, bundle, placements, *, levels=(), optimization=None):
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
        self.rectangular = False
        self.shapes = {}
        self.z = 0
        self.optimization = optimization
        self.independent = bool(levels)
        self.groups = [list(level) for level in levels] if levels else [list(placements)]
        self.pallet = box(0, 0, pallet.length_mm, pallet.width_mm)
        limit = pallet.max_overhang_mm
        working_size(pallet.length_mm, pallet.width_mm, limit, pallet.overhang_y)
        self.envelope = box(-limit, -pallet.overhang_y, pallet.length_mm + limit, pallet.width_mm + pallet.overhang_y)

    @property
    def placements(self):
        return self.groups[self.z]

    @property
    def layer_placements(self):
        if not self.independent:
            return []
        last = max((i+1 for i, group in enumerate(self.groups) if group), default=0)
        return self.groups[:last]

    @property
    def layer_sizes(self):
        return tuple(map(len, self.layer_placements))

    def import_variant(self, variant):
        dx, dy = variant.display_offset()
        layers = variant.layer_placements or [variant.placements] * variant.layers
        self.groups = [[ManualPlacement(p.x_mm+dx, p.y_mm+dy, p.rotated, p.half_turned, p.flipped)
                        for p in level] for level in layers]
        self.independent = True
        self.z = 0

    def profile(self, placement):
        key = 90 * placement.rotated + 180 * placement.half_turned, placement.flipped
        if key not in self.shapes:
            self.shapes[key] = orient(self.geometry, *key)
        return affinity.translate(self.shapes[key], placement.x_mm, placement.y_mm)

    def can_flip(self, piece):
        return self.bundle.mirror_enabled and not self.rectangular

    def validate(self):
        bodies = []
        bounds = self.bundle.mode == "dxf_bounds"
        for level, pieces in enumerate(self.groups):
            z = round(self.base_height_mm + level*self.bundle_height_mm, 9)
            bodies.extend(Body((z, i), round(z+self.bundle_height_mm, 9), self.profile(p), bounds)
                          for i, p in enumerate(pieces))
        threshold = self.optimization.minimum_support_percent if self.optimization else 95
        report = validate(bodies, self.envelope, self.base_height_mm, self.limit, threshold)
        for index, group in enumerate(self.groups):
            for i, piece in enumerate(group):
                if piece.flipped and not self.can_flip(piece):
                    report.add("Переворот запрещён", (round(self.base_height_mm+index*self.bundle_height_mm, 9), i))
        if self.optimization and self.optimization.layer_mode == "vertical":
            for lower, upper in zip(self.groups, self.groups[1:]):
                if not set(upper).issubset(lower):
                    report.add("Нарушено совмещение вертикальных стопок")
                    break
        return report

    def warnings(self):
        return self.validate().message()

    @property
    def layers(self):
        if self.independent:
            return len(self.layer_placements)
        return max(1, self.fitting_layers) if self.placements else max(0, self.fitting_layers)

    @property
    def bundles_per_layer(self):
        return len(self.groups[0])

    @property
    def total_bundles(self):
        return sum(self.layer_sizes) if self.independent else self.layers * self.bundles_per_layer

    def summary(self):
        profiles = [self.profile(p) for p in self.groups[0]]
        contact = [shape.intersection(self.pallet).area for shape in profiles]
        footprint = union_all(profiles)
        inside = footprint.intersection(self.pallet).area
        outside = footprint.difference(self.pallet).area
        edges = [0.0] * 4
        for shape in (self.profile(p) for group in self.groups for p in group):
            x0, y0, x1, y1 = shape.bounds
            for index, edge in enumerate((-x0, x1 - self.pallet_length_mm, -y0, y1 - self.pallet_width_mm)):
                edges[index] = max(edges[index], edge)
        support = min((100 * area / shape.area for shape, area in zip(profiles, contact)), default=0)
        return 100 * inside / self.pallet.area, edges, max(0, outside), support
