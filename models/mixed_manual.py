"""Editable levels for a single mixed pallet, in pallet coordinates."""
from dataclasses import dataclass

from shapely import Polygon, STRtree, affinity, box, union_all

from geometry.orientation import orient
from geometry.dxf_importer import import_dxf
from models.manual_layer import ManualPlacement
from optimization.mixed import Placement


@dataclass(frozen=True)
class Piece(ManualPlacement):
    item: int = 0
    half_turned: bool = False
    flipped: bool = False


class MixedLayer:
    def __init__(self, project, positions):
        p = project.pallet
        self.project = project
        self.pallet = box(0, 0, p.length_mm, p.width_mm)
        m = p.max_overhang_mm
        self.envelope = box(-m, -m, p.length_mm+m, p.width_mm+m)
        self.z = p.base_height_mm
        self.groups = {self.z: []}
        self.shapes = {}
        self.previous_tops = {}
        for pos in positions:
            self.groups.setdefault(pos.z, []).append(Piece(pos.x, pos.y, pos.rotated, pos.item,
                                                          pos.half_turned, pos.flipped))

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
                          piece.half_turned, piece.flipped)
                for z in sorted(self.groups) for piece in self.groups[z]]

    def top(self, z, piece):
        return round(z + self.project.order[piece.item].bundle.bundle_height_mm, 9)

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

    def context(self):
        for z, group in self.groups.items():
            if z < self.z:
                for piece in group:
                    if self.top(z, piece) >= self.z:
                        yield self.profile(piece)

    def inside_hole(self, repeat):
        """Check closed holes at overlapping elevations, including across edited levels."""
        levels = {self.z: self.placements} if repeat else self.groups
        pieces = [(z, self.top(z, p), self.profile(p)) for z, group in levels.items() for p in group]
        holes = [(i, Polygon(ring)) for i, (_, _, shape) in enumerate(pieces)
                 for ring in shape.interiors]
        if not holes:
            return False
        tree = STRtree([shape for _, _, shape in pieces])
        for i, hole in holes:
            z, top, _ = pieces[i]
            for j in tree.query(hole):
                other_z, other_top, shape = pieces[j]
                if i != j and z < other_top and other_z < top and hole.covers(shape):
                    return True
        return False

    def warnings(self):
        p = self.project.pallet
        warnings = []
        shapes = [self.profile(piece) for piece in self.placements]
        boundary = self.envelope.buffer(1e-8)
        if any(not boundary.covers(shape) for shape in shapes):
            warnings.append("Выход за рабочую область")
        tops = [self.top(self.z, piece) for piece in self.placements]
        if any(top > p.max_total_height_mm + 1e-8 for top in tops):
            warnings.append("Превышена высота")
        # Include the old tops when removing the last support under a level.
        affected = (set(tops) | self.previous_tops.get(self.z, set())) & self.groups.keys()
        self.previous_tops[self.z] = affected
        upper = {z: [] for z in affected if self.groups[z]}
        if upper:
            for z, group in self.groups.items():
                if z >= max(upper):
                    continue
                for piece in group:
                    top = self.top(z, piece)
                    if top in upper:
                        upper[top].append(self.profile(piece))
            for z, surfaces in upper.items():
                area = union_all(surfaces)
                if any(self.profile(piece).difference(area).area > 1e-6 for piece in self.groups[z]):
                    warnings.append(f"Неполная опора на высоте {z:g} мм")
        supports = []
        others = []
        ceiling = max(tops, default=self.z)
        for z, group in self.groups.items():
            if z == self.z or z >= ceiling:
                continue
            for piece in group:
                top = self.top(z, piece)
                if top == self.z:
                    supports.append(self.profile(piece))
                elif top > self.z:
                    others.append((z, self.profile(piece)))
        if self.z > p.base_height_mm and shapes:
            support = union_all(supports)
            if any(shape.difference(support).area > 1e-6 for shape in shapes):
                warnings.append("Неполная опора")
        tree = STRtree(shapes + [shape for _, shape in others])
        for i, shape in enumerate(shapes):
            for j in tree.query(shape):
                if j <= i:
                    continue
                if j >= len(shapes) and others[j-len(shapes)][0] >= tops[i]:
                    continue
                if shape.intersection(tree.geometries[j]).area > 1e-6:
                    warnings.append("Пересечение пачек")
                    return " · ".join(warnings)
        return " · ".join(warnings)
