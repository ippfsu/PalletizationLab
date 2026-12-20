"""Material contact between mixed bundle levels, in pallet coordinates."""
from collections import defaultdict
from dataclasses import replace

from shapely import affinity, box, union_all

from geometry.manual_validation import contact_fraction
from models.mixed_manual import MixedLayer, Piece


class MaterialSupport:
    def __init__(self, project, control):
        self.profiles = MixedLayer(project, [])
        self.rows = project.order
        self.control = control

    def shape(self, pos):
        self.control.checkpoint()
        return self.profiles.profile(Piece(pos.x, pos.y, pos.rotated, pos.item,
                                           pos.half_turned, pos.flipped))

    def top(self, pos):
        return round(pos.z + self.rows[pos.item].bundle.height_for(pos.short_boxes), 9)

    def minimum(self, pallet):
        """Return the weakest interlayer contact and its elevation, excluding the deck."""
        tops = defaultdict(list)
        levels = defaultdict(list)
        for pos in pallet:
            self.control.checkpoint()
            tops[self.top(pos)].append(pos)
            if pos.z > self.profiles.project.pallet.base_height_mm + 1e-8:
                levels[round(pos.z, 9)].append(pos)
        weakest = None
        for z, level in levels.items():
            support = union_all([self.shape(p) for p in tops[z]])
            for pos in level:
                shape = self.shape(pos)
                fraction = contact_fraction(shape, support)
                if weakest is None or fraction < weakest[0]:
                    weakest = fraction, z
        return weakest

    def improve(self, pallet):
        """Translate a separate upper stack as a unit on a kit's flat top."""
        base = [p for p in pallet if self.rows[p.item].kit]
        upper = [p for p in pallet if not self.rows[p.item].kit]
        if not base or not upper:
            return pallet
        z = min(round(p.z, 9) for p in upper)
        if max(map(self.top, base)) != z:
            return pallet
        surface = [p for p in base if self.top(p) == z]
        if all(self.rows[p.item].bundle.mode == "rectangular" for p in surface):
            return pallet
        shapes = [self.shape(p) for p in surface]
        material = union_all(shapes)
        deck = union_all([box(*s.bounds) for s in shapes]).buffer(1e-8, join_style="mitre")
        feet = [self.shape(p) for p in upper if round(p.z, 9) == z]
        x, y, right, back = union_all(feet).bounds
        if not deck.covers(box(x, y, right, back)):
            return pallet

        def score(dx, dy):
            worst = 1.
            for foot in feet:
                self.control.checkpoint()
                moved = affinity.translate(foot, dx, dy)
                worst = min(worst, moved.intersection(material).area / foot.area)
            return round(worst, 9), -(dx*dx + dy*dy)

        best = score(0, 0)
        if best[0] == 1:
            return pallet
        shift = (0, 0)
        a, b, c, d = material.bounds
        # Include the original position and both edges on each axis.
        def samples(low, high):
            return sorted({0., *(low + (high-low)*i/4 for i in range(5))})

        for dx in samples(a-x, c-right):
            for dy in samples(b-y, d-back):
                if not deck.covers(box(x+dx, y+dy, right+dx, back+dy)):
                    continue
                candidate = score(dx, dy)
                if candidate > best:
                    best, shift = candidate, (dx, dy)
        if shift == (0, 0):
            return pallet
        return [p if self.rows[p.item].kit else replace(p, x=p.x+shift[0], y=p.y+shift[1])
                for p in pallet]
