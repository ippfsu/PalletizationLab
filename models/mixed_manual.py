"""Editable levels for a single mixed pallet, in pallet coordinates."""
from dataclasses import dataclass, replace

from shapely import affinity, box

from geometry.pallet_bounds import working_size
from geometry.manual_validation import Body, validate

from geometry.orientation import orient
from geometry.dxf_importer import import_dxf
from models.manual_layer import PlanPosition
from optimization.mixed import Placement
from optimization.short_bundles import CoveredBundle, assign


@dataclass(frozen=True)
class Piece(PlanPosition):
    item: int = 0
    half_turned: bool = False
    flipped: bool = False
    short_boxes: int = 0


class MixedLayer:
    def __init__(self, project, positions, *, previous=None):
        self.previous = previous
        p = project.pallet
        self.project = project
        self.pallet = box(0, 0, p.length_mm, p.width_mm)
        self.active_item = 0
        self.envelopes = {}
        self.z = p.base_height_mm
        self.groups = {self.z: []}
        self.shapes = {}
        for pos in positions:
            self.groups.setdefault(pos.z, []).append(Piece(pos.x, pos.y, pos.rotated, pos.item,
                                                          pos.half_turned, pos.flipped, pos.short_boxes))

    def deck(self):
        item = next((level[0].item for level in self.groups.values() if level), self.active_item)
        return self.project.group_pallet(self.project.order[item].group) if self.project.order else self.project.pallet

    @property
    def envelope(self):
        p = self.deck()
        x, y = p.max_overhang_mm, p.overhang_y
        key = p.length_mm, p.width_mm, x, y
        if key not in self.envelopes:
            working_size(*key)
            self.envelopes[key] = box(-x, -y, p.length_mm+x, p.width_mm+y)
        return self.envelopes[key]

    @property
    def placements(self):
        return self.groups.setdefault(self.z, [])

    @property
    def bundles_per_layer(self):
        return len(self.placements)

    @property
    def layers(self):
        return sum(bool(group) for group in self.groups.values())

    def positions(self):
        return [Placement(piece.item, piece.x_mm, piece.y_mm, z, piece.rotated,
                          piece.half_turned, piece.flipped, piece.short_boxes)
                for z in sorted(self.groups) for piece in self.groups[z]]

    def top(self, z, piece):
        return round(z + self.project.order[piece.item].bundle.height_for(piece.short_boxes), 9)

    def levels(self):
        heights = {self.project.pallet.base_height_mm, self.z}
        for z, group in self.groups.items():
            if group:
                heights.add(z)
                heights.update(self.top(z, piece) for piece in group)
        return sorted(heights)

    def profile(self, piece):
        key = piece.item, piece.rotated, piece.half_turned, piece.flipped
        if key not in self.shapes:
            b = self.project.order[piece.item].bundle
            if b.mode == "rectangular":
                shape = box(0, 0, b.box_length_mm, b.box_width_mm)
            else:
                shape = import_dxf(b.dxf_source).candidates[b.dxf_candidate_index].geometry
            angle = 90 * piece.rotated + 180 * piece.half_turned
            self.shapes[key] = orient(shape, angle, piece.flipped)
        return affinity.translate(self.shapes[key], piece.x_mm, piece.y_mm)

    def can_flip(self, piece):
        bundle = self.project.order[piece.item].bundle
        return bundle.mode != "rectangular" and bundle.mirror_enabled

    def context(self):
        for z, group in self.groups.items():
            if z < self.z:
                for piece in group:
                    if self.top(z, piece) >= self.z:
                        yield self.profile(piece)

    def validate(self, repeat=False, checkpoint=lambda: None):
        pallet = self.deck()
        base = pallet.base_height_mm
        levels = {self.z: self.placements} if repeat else self.groups
        blocked = None
        if not repeat and self.previous is not None:
            try:
                marked = iter(assign(self.project, self.positions(), self.previous, checkpoint))
                for z in sorted(self.groups):
                    for i, piece in enumerate(self.groups[z]):
                        boxes = next(marked).short_boxes
                        if boxes != piece.short_boxes:
                            self.groups[z][i] = replace(piece, short_boxes=boxes)
            except CoveredBundle as exc:
                blocked = exc
        bodies = []
        for z, pieces in levels.items():
            for i, piece in enumerate(pieces):
                checkpoint()
                bundle = self.project.order[piece.item].bundle
                bottom = base if repeat else z
                bodies.append(Body((bottom, i), self.top(bottom, piece), self.profile(piece),
                                   bundle.mode == "dxf_bounds", bool(piece.short_boxes)))
        report = validate(bodies, self.envelope, base, pallet.max_total_height_mm,
                        self.project.optimization.minimum_support_percent, checkpoint)
        if blocked:
            report.add(str(blocked), *((z, i) for z, group in levels.items()
                                       for i, piece in enumerate(group) if piece.item == blocked.item))
        for z, group in levels.items():
            for i, piece in enumerate(group):
                if piece.flipped and not self.project.order[piece.item].bundle.mirror_enabled:
                    report.add("Переворот запрещён", (base if repeat else z, i))
        if not repeat and self.project.optimization.layer_mode == "vertical":
            from optimization.bonding import vertical
            if not vertical(self.project, self.positions()):
                report.add("Нарушено совмещение вертикальных стопок")
        return report

    def inside_hole(self, repeat):
        return self.validate(repeat).hole

    def warnings(self):
        return self.validate().message()


def excess(project, counts):
    if project.auto_quantity:
        return ""
    return ", ".join(f"№ {i+1} на {counts[i]-row.quantity} пач."
                     for i, row in enumerate(project.order) if counts[i] > row.quantity)
