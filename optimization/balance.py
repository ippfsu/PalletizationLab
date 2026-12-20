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
        key = pos.item, pos.rotated, pos.half_turned, pos.flipped, pos.short_boxes
        if key not in self.profiles:
            b = self.project.order[pos.item].bundle
            a, c = b.box_length_mm, b.box_width_mm
            if pos.rotated:
                a, c = c, a
            if b.mode == "rectangular":
                shape = key[:4] if self.project.optimization.layer_mode == "vertical" else (a, c)
                data = shape, a*c, a/2, c/2
            else:
                from geometry.dxf_importer import import_dxf
                from geometry.orientation import orient
                shape = import_dxf(b.dxf_source).candidates[b.dxf_candidate_index].geometry
                shape = orient(shape, 90*pos.rotated + 180*pos.half_turned, pos.flipped)
                centre = shape.centroid
                data = key[:4], shape.area, centre.x, centre.y
            self.profiles[key] = (*data, a, c, b.height_for(pos.short_boxes))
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

    def _split_pair(self, high, low):
        """Try repartitioning two small stacks when no single exchange helps."""
        items = high + low
        if len(items) > 14:
            return False
        heights = [self.profile(p)[-1] for p in items]
        if len(set(heights)) == 1:
            return False
        total = fsum(heights)
        best = abs(self._height(high)-self._height(low))
        take = None
        # The complementary partition has the same gap. Fix the last item.
        sums = [0.]
        for i, height in enumerate(heights[:-1]):
            self.control.checkpoint()
            start = len(sums)
            for k in range(start):
                value = sums[k]+height
                sums.append(value)
                gap = abs(total-2*value)
                if gap < best-1e-7:
                    best, take = gap, start+k
            if best < 1e-7:
                break
        if take is None:
            return False
        high[:] = [p for i, p in enumerate(items) if take & (1 << i)]
        low[:] = [p for i, p in enumerate(items) if not take & (1 << i)]
        return True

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
                if not self._split_pair(high, low):
                    break
                heights[hi], heights[lo] = self._height(high), self._height(low)
                changed = True
                continue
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

    def _translation(self, mx, my, volume, left, front, right, back):
        def shift(moment, low, high, allowance):
            # A rigid translation must keep the entire footprint on the deck.
            inset = max(0, -allowance)
            low, high = low-inset, high-inset
            if low+high < -1e-8:
                return 0.
            return max(-low, min(high, -moment/volume))

        deck = self.project.pallet
        return shift(mx, left, right, deck.max_overhang_mm), shift(my, front, back, deck.overhang_y)

    def _aligned_rows(self, pallet, vertical):
        deck = self.project.pallet
        length, width = deck.length_mm, deck.width_mm
        if vertical:
            length, width = width, length
        levels = defaultdict(lambda: defaultdict(list))
        for i, p in enumerate(pallet):
            if i % 256 == 0:
                self.control.checkpoint()
            w, h = self.profile(p)[4:6]
            if vertical:
                levels[p.z][p.x].append((p.y, i, h, w))
            else:
                levels[p.z][p.y].append((p.x, i, w, h))
        trial = list(pallet)
        for level in levels.values():
            self.control.checkpoint()
            rows = [level[key] for key in sorted(level)]
            depths = [max(h for _, _, _, h in row) for row in rows]
            y = (width-sum(depths))/2
            for row, depth in zip(rows, depths):
                x = (length-sum(w for _, _, w, _ in row))/2
                for _, i, w, _ in sorted(row):
                    trial[i] = replace(pallet[i], x=y if vertical else x, y=x if vertical else y)
                    x += w
                y += depth
        return trial

    def compact_layers(self, pallet):
        """Close internal gaps without changing levels or the outer limits."""
        levels = defaultdict(list)
        for i, pos in enumerate(pallet):
            levels[pos.z].append(i)
        if len(levels) < 2 or max(map(len, levels.values())) > 128:
            return pallet
        sizes = [self.profile(pos)[4:] for pos in pallet]
        layers = [levels[z] for z in sorted(levels)]
        # A horizontal sweep requires independent, non-interleaving levels.
        for lower, upper in zip(layers, layers[1:]):
            if any(abs(pallet[i].z + sizes[i][2] - pallet[upper[0]].z) > 1e-8
                   and not pallet[i].short_boxes for i in lower):
                return pallet

        def overlap(a, b, axis):
            start = coords[a][axis]
            other = coords[b][axis]
            return min(start + sizes[a][axis], other + sizes[b][axis]) - max(start, other)

        def quality():
            sides = bond = 0.
            for k, layer in enumerate(layers):
                self.control.checkpoint()
                for n, i in enumerate(layer):
                    for j in layer[:n]:
                        x, y = overlap(i, j, 0), overlap(i, j, 1)
                        if x > 1e-8 and y > 1e-8:
                            return None
                        if abs(x) < 1e-8:
                            sides += max(0., y)
                        if abs(y) < 1e-8:
                            sides += max(0., x)
                    if not k:
                        continue
                    area = sizes[i][0]*sizes[i][1]
                    parts = []
                    for j in layers[k-1]:
                        x, y = overlap(i, j, 0), overlap(i, j, 1)
                        if x > 1e-8 and y > 1e-8:
                            if pallet[j].short_boxes:
                                return None
                            parts.append(x*y/area)
                    if sum(parts) < 1-1e-8:
                        return None
                    bond += (1-sum(f*f for f in parts))/len(layer)
            return sides, bond

        coords = [[p.x, p.y] for p in pallet]
        best = None
        for axis in (0, 1):
            for direction in (1, -1):
                old = [xy.copy() for xy in coords]
                for layer in layers[1:]:
                    self.control.checkpoint()
                    # Work from the leading edge. Stop at the nearest blocker
                    # and leave the outermost piece in every strip in place.
                    for i in sorted(layer, key=lambda j: -direction*coords[j][axis]):
                        edges = [coords[j][axis] + (sizes[j][axis] if direction < 0 else -sizes[i][axis])
                                 for j in layer if direction*(coords[j][axis]-coords[i][axis]) > 1e-8
                                 and overlap(i, j, 1-axis) > 1e-8]
                        if edges:
                            coords[i][axis] = min(edges) if direction > 0 else max(edges)
                if coords == old:
                    continue
                candidate = [replace(p, x=x, y=y) for p, (x, y) in zip(pallet, coords)]
                score = quality()
                coords, trial = old, coords
                if score is None:
                    continue
                if best is None:
                    best = quality()
                    if best is None:
                        return pallet
                if (score[0] > best[0]+1e-7 and score[1] >= best[1]-1e-8
                        and self.metrics(candidate)[0] <= self.metrics(pallet)[0]+1e-8):
                    pallet, coords, best = candidate, trial, score
        return pallet

    def center_rows(self, pallet):
        """Close gaps in rectangular levels without changing any elevation."""
        from optimization.mixed_support import MaterialSupport

        deck = self.project.pallet
        moments = self._moments(pallet)
        mx, my, volume, left, front, right, back = moments
        if min(left, front, right, back) < -1e-8:
            return pallet
        # A bridge prevents column exchanges, but can move with the whole load.
        dx, dy = self._translation(*moments)
        best = [replace(p, x=p.x+dx, y=p.y+dy) for p in pallet] if dx or dy else pallet
        offset = hypot(mx/volume+dx, my/volume+dy)
        if offset < 1e-7:
            return best
        for vertical in (False, True):
            trial = self._aligned_rows(pallet, vertical)
            data = self._moments(trial)
            tx, ty, _, x0, y0, x1, y1 = data
            if (x0+x1 < left+right-1e-8 or y0+y1 < front+back-1e-8
                    or min(x0, x1) < max(0, -deck.max_overhang_mm)-1e-8
                    or min(y0, y1) < max(0, -deck.overhang_y)-1e-8):
                continue
            dx, dy = self._translation(*data)
            distance = hypot(tx/volume+dx, ty/volume+dy)
            if distance >= offset-1e-7:
                continue
            trial = [replace(p, x=p.x+dx, y=p.y+dy) for p in trial]
            contact = MaterialSupport(self.project, self.control).minimum(trial)
            if contact is None or contact[0] >= 1-1e-9:
                best, offset = trial, distance
        return best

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

        margins = volume, left, front, right, back
        dx, dy = self._translation(mx, my, *margins)
        if changed:
            old_x, old_y = initial
            old_dx, old_dy = self._translation(old_x, old_y, *margins)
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

    def spread_vertical(self, pallet):
        """Repack the same pallet inventory at lower height limits, using deck space."""
        from collections import Counter
        from optimization.mixed import _pack_group

        deck = self.project.pallet
        if min(deck.length_mm, deck.width_mm) <= 0:
            return pallet
        counts = Counter(p.item for p in pallet)
        ids = sorted(counts)
        rows = [replace(self.project.order[i], quantity=counts[i], kit=0, per_kit=0,
                        box_quantity=0) for i in ids]
        # All quantities are fixed on this pallet. Repacking the whole inventory
        # preserves kit ratios. Never introduce extra overhang or a second pallet.
        heights = [row.bundle.bundle_height_mm for row in rows]
        peak = max(p.z-deck.base_height_mm+self.profile(p)[-1] for p in pallet)
        lower = max(max(heights), sum(self.profile(p)[1]*self.profile(p)[-1] for p in pallet)
                    / (deck.length_mm*deck.width_mm))
        if lower >= peak-1e-7:
            return pallet
        best = pallet
        offset = self.metrics(pallet)[0]
        upper = peak
        for step in range(8):
            self.control.checkpoint()
            target = lower if step == 0 else (lower+upper)/2
            # A strict column always ends at an integer multiple of its own height.
            limit = max(int((target+1e-8)/h)*h for h in heights)
            if step and upper-lower < 1e-6:
                break
            if step and limit <= lower+1e-8:
                break
            trial = replace(self.project, order=rows, auto_quantity=False,
                            pallet=replace(deck, max_overhang_mm=min(0, deck.max_overhang_mm),
                                           width_overhang_mm=min(0, deck.overhang_y),
                                           max_total_height_mm=round(deck.base_height_mm+limit, 9)))
            loads, left = _pack_group(trial, control=self.control, template=())
            if len(loads) != 1 or any(left):
                lower = target
                continue
            candidate = self.improve([replace(p, item=ids[p.item]) for p in loads[0]])
            actual = max(p.z-deck.base_height_mm+self.profile(p)[-1] for p in candidate)
            if actual < peak-1e-7 and self.metrics(candidate)[0] <= offset+1e-7:
                best, peak = candidate, actual
            upper = actual
            if not step:
                break
        return best
