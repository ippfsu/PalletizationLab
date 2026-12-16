"""Geometric load balance for automatic mixed pallets, assuming uniform density."""
from collections import defaultdict
from dataclasses import replace
from math import hypot, fsum


class Balance:
    def __init__(self, project, control):
        self.project = project
        self.control = control
        self.profiles = {}

    def profile(self, pos):
        """Compatible columns have identical occupied shapes at every elevation."""
        key = pos.item, pos.rotated, pos.half_turned, pos.flipped
        if key not in self.profiles:
            b = self.project.order[pos.item].bundle
            a, c = b.box_length_mm, b.box_width_mm
            if pos.rotated:
                a, c = c, a
            if b.mode == "rectangular":
                data = (a, c), a*c, a/2, c/2
            else:
                from geometry.dxf_importer import import_dxf
                from geometry.orientation import orient
                shape = import_dxf(b.dxf_source).candidates[b.dxf_candidate_index].geometry
                shape = orient(shape, 90*pos.rotated + 180*pos.half_turned, pos.flipped)
                centre = shape.centroid
                data = key, shape.area, centre.x, centre.y
            self.profiles[key] = (*data, a, c, b.bundle_height_mm)
        return self.profiles[key]

    def _columns(self, pallet, *, protect_edges=False):
        stacks = defaultdict(list)
        for i, pos in enumerate(pallet):
            if i % 256 == 0:
                self.control.checkpoint()
            stacks[self.profile(pos)[0], pos.x, pos.y].append(pos)
        groups = defaultdict(list)
        for (shape, x, y), stack in stacks.items():
            stack.sort(key=lambda pos: pos.z)
            z = self.project.pallet.base_height_mm
            for pos in stack:
                if abs(pos.z-z) > 1e-7:
                    # A bridge or interleaved layers must stay together.
                    return {}
                z += self.profile(pos)[-1]
            if protect_edges:
                # Do not transfer additional bundles onto an overhanging base.
                p = self.project.pallet
                a, b = self.profile(stack[0])[4:6]
                if x < 0 or y < 0 or x+a > p.length_mm or y+b > p.width_mm:
                    groups[("fixed", x, y, shape)].append(stack)
                    continue
            groups[shape].append(stack)
        return groups

    def _moments(self, pallet):
        p = self.project.pallet
        volume = mx = my = 0.
        left, front, right, back = float("inf"), float("inf"), -float("inf"), -float("inf")
        for i, pos in enumerate(pallet):
            if i % 256 == 0:
                self.control.checkpoint()
            _, area, cx, cy, a, c, height = self.profile(pos)
            v = area*height
            volume += v
            mx += v*(pos.x+cx-p.length_mm/2)
            my += v*(pos.y+cy-p.width_mm/2)
            left, front = min(left, pos.x), min(front, pos.y)
            right, back = max(right, pos.x+a), max(back, pos.y+c)
        return mx, my, volume, left, front, p.length_mm-right, p.width_mm-back

    def metrics(self, pallet):
        mx, my, volume, *_ = self._moments(pallet)
        tops = [stack[-1].z+self.profile(stack[-1])[-1]
                for group in self._columns(pallet).values() for stack in group]
        return hypot(mx, my)/volume, max(tops)-min(tops) if tops else None

    def _height(self, stack):
        return fsum(self.profile(pos)[-1] for pos in stack)

    def _level(self, stacks):
        # Exchange bundles only where both columns retain their full footprints.
        heights = list(map(self._height, stacks))
        changed = False
        for _ in range(min(32, len(stacks))):
            self.control.checkpoint()
            hi, lo = heights.index(max(heights)), heights.index(min(heights))
            gap = heights[hi]-heights[lo]
            if gap < 1e-7:
                break
            high, low = stacks[hi], stacks[lo]
            donors = {self.profile(pos)[-1]: i for i, pos in enumerate(high)}
            receivers = {self.profile(pos)[-1]: i for i, pos in enumerate(low)}
            if len(high) > 1:
                receivers[0.] = None
            if len(donors)*len(receivers) > 4096:
                break
            options = [(abs(gap-2*(a-b)), a, b) for a in donors for b in receivers
                       if 1e-7 < a-b < gap-1e-7]
            if not options:
                break
            _, a, b = min(options)
            i, j = donors[a], receivers[b]
            if j is None:
                low.append(high.pop(i))
            else:
                high[i], low[j] = low[j], high[i]
            heights[hi] -= a-b
            heights[lo] += a-b
            changed = True
        return changed

    def improve(self, pallet):
        groups = self._columns(pallet, protect_edges=True)
        if not groups:
            return pallet
        mx, my, volume, left, front, right, back = self._moments(pallet)
        initial = mx, my
        rebuilt = []
        changed = False
        for stacks in groups.values():
            self.control.checkpoint()
            coords = [(s[0].x, s[0].y) for s in stacks]
            if len(stacks) == 1:
                rebuilt.append((coords[0], stacks[0]))
                continue
            before = list(map(self._height, stacks))
            area = self.profile(stacks[0][0])[1]
            if self._level(stacks):
                changed = True
                for (x, y), stack, old in zip(coords, stacks, before):
                    delta = (self._height(stack)-old)*area
                    mx += delta*x
                    my += delta*y
            heights = list(map(self._height, stacks))
            # Swap entire columns to reduce the horizontal moment without changing heights.
            if len(stacks) <= 256 and max(heights)-min(heights) > 1e-7:
                for _ in range(8):
                    self.control.checkpoint()
                    best, swap = mx*mx+my*my, None
                    for i, (x, y) in enumerate(coords):
                        for j in range(i):
                            d = (heights[i]-heights[j])*area
                            if not d:
                                continue
                            u, v = coords[j]
                            tx, ty = mx+d*(u-x), my+d*(v-y)
                            if tx*tx+ty*ty < best-1e-8:
                                best, swap = tx*tx+ty*ty, (i, j, tx, ty)
                    if not swap:
                        break
                    i, j, mx, my = swap
                    stacks[i], stacks[j] = stacks[j], stacks[i]
                    heights[i], heights[j] = heights[j], heights[i]
                    changed = True
            rebuilt.extend(zip(coords, stacks))

        def shift(moment, low, high):
            # A rigid translation must keep the entire footprint on the deck.
            if low+high < -1e-8:
                return 0.
            return max(-low, min(high, -moment/volume))

        dx, dy = shift(mx, left, right), shift(my, front, back)
        if changed:
            old_x, old_y = initial
            old_dx, old_dy = shift(old_x, left, right), shift(old_y, front, back)
            previous = hypot(old_x/volume+old_dx, old_y/volume+old_dy)
            if hypot(mx/volume+dx, my/volume+dy) > previous+1e-7:
                changed = False
                dx, dy = old_dx, old_dy
        if not changed:
            if max(abs(dx), abs(dy)) < 1e-8:
                return pallet
            return [replace(pos, x=pos.x+dx, y=pos.y+dy) for pos in pallet]
        result = []
        for (x, y), stack in rebuilt:
            z = self.project.pallet.base_height_mm
            for pos in stack:
                result.append(replace(pos, x=x+dx, y=y+dy, z=z))
                z += self.profile(pos)[-1]
        return sorted(result, key=lambda pos: pos.z)
