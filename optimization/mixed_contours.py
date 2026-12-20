"""Bounded mixed contour searches using repeated columns or independent levels."""
from collections import Counter
from dataclasses import dataclass, replace
from functools import cached_property
from math import ceil, floor

from shapely import Polygon, affinity, box, union_all

from geometry.dxf_importer import import_dxf
from geometry.orientation import orient
from models.kits import requirements
from optimization.mixed import Placement, _pack_group, footprint_area
from optimization.polygonal import optimize_polygonal
from optimization.search_control import SearchStopped


@dataclass(frozen=True)
class Column:
    pose: Placement
    zone: Polygon
    count: int
    material: Polygon

    @cached_property
    def bounds(self):
        return self.zone.bounds


def _overlaps(zone, columns):
    # Edge and point contacts have zero area. Use actual translated bounds
    # without rounding, then retain the exact test for concave profiles.
    left, bottom, right, top = zone.bounds
    for col in columns:
        a, b, c, d = col.bounds
        if right <= a or top <= b or left >= c or bottom >= d:
            continue
        if zone.intersection(col.zone).area > 1e-8:
            return True
    return False


def _vertices(zone):
    # Limit only the source of candidate translations. Test the original boundary.
    points = list(zone.exterior.coords)[:-1]
    if len(points) > 24:
        points = [points[i*len(points)//24] for i in range(24)]
    return points


def _options(row, i, z, files):
    b = row.bundle
    shape = box(0, 0, b.box_length_mm, b.box_width_mm)
    if b.mode != "rectangular":
        if b.dxf_source not in files:
            files[b.dxf_source] = import_dxf(b.dxf_source).candidates
        candidate = files[b.dxf_source][b.dxf_candidate_index]
        if (abs(candidate.length_mm-b.box_length_mm) > 1e-6 or
                abs(candidate.width_mm-b.box_width_mm) > 1e-6):
            raise ValueError(f"Изменились габариты DXF для {row.name}")
        shape = candidate.geometry
    options = []
    for flip in ([False, True] if b.mode != "rectangular" and b.mirror_enabled else [False]):
        for angle in range(0, 360, 90):
            material = orient(shape, angle, flip)
            # A closed hole never creates an available place for another column.
            zone = material.envelope if b.mode == "dxf_bounds" else Polygon(material.exterior)
            if any(material.equals(old.material) for old in options):
                continue
            pose = Placement(i, 0, 0, z, bool(angle % 180), angle >= 180, flip)
            options.append(Column(pose, zone, 0, material))
    return options, shape.area * b.bundle_height_mm


def _contacts(zone, columns, width, depth):
    _, _, w, h = zone.bounds
    xmax, ymax = width-w, depth-h
    if min(xmax, ymax) < -1e-8:
        return []
    points = {(0., 0.), (xmax, 0.), (0., ymax), (xmax, ymax)}
    vertices = _vertices(zone)
    for col in columns:
        a, b, c, d = col.bounds
        points.update(((c, b), (a, d), (a-w, b), (a, b-h), (c, 0.), (0., d)))
        for x, y in _vertices(col.zone):
            for u, v in vertices:
                points.add((x-u, y-v))
    return sorted(((x, y) for x, y in points if -1e-8 <= x <= xmax+1e-8
                   and -1e-8 <= y <= ymax+1e-8), key=lambda pt: (pt[1], pt[0]))


def complete_columns(project, fixed, counts, short_tops, control):
    """Find missing kit footprints around fixed stacks in working-area coordinates."""
    from models.mixed_manual import MixedLayer, Piece

    p = project.pallet
    dx, dy = p.max_overhang_mm, p.overhang_y
    layer = MixedLayer(project, fixed)
    fixed_columns = []
    for piece in layer.placements:
        control.checkpoint()
        material = layer.profile(replace(piece, x_mm=piece.x_mm+dx, y_mm=piece.y_mm+dy))
        mode = project.order[piece.item].bundle.mode
        zone = material.envelope if mode == "dxf_bounds" else Polygon(material.exterior)
        pose = Placement(piece.item, piece.x_mm+dx, piece.y_mm+dy, p.base_height_mm,
                         piece.rotated, piece.half_turned, piece.flipped)
        fixed_columns.append(Column(pose, zone, 1, material))

    search = _Search(project, control)

    def attempt(order):
        columns = fixed_columns.copy()
        added = []
        for i in order:
            slots = search.capacity[i]
            if not slots:
                return None
            # At most one column can use the space above the last full slot.
            extra = (i in short_tops and project.order[i].bundle.mode != "polygonal" and
                     round(p.base_height_mm + slots*search.heights[i] + short_tops[i][1], 9)
                     <= p.max_total_height_mm)
            for _ in range(max(1, (counts[i] - extra + slots - 1)//slots)):
                col = search.place(i, columns, 0, compact=True)
                if col is None:
                    return None
                columns.append(col)
                pose = col.pose
                added.append(Piece(pose.x-dx, pose.y-dy, pose.rotated, i, pose.half_turned, pose.flipped))
        return added

    try:
        by_volume = sorted(counts, key=search.volumes.__getitem__, reverse=True)
        result = attempt(by_volume)
        if result is None and len(counts) > 1:
            # A tall, narrow insert may have taken the only large notch.
            # Retry from the fixed columns within the same search budget.
            by_area = sorted(counts, key=lambda i: search.poses[i][0].zone.area, reverse=True)
            if by_area != by_volume:
                return attempt(by_area)
        return result
    except _BudgetReached:
        return None


class _BudgetReached(Exception):
    pass


class _Search:
    def __init__(self, project, control):
        self.control = control
        self.project = project
        p = project.pallet
        self.width = p.length_mm + 2*p.max_overhang_mm
        self.depth = p.width_mm + 2*p.overhang_y
        self.heights = [r.bundle.bundle_height_mm for r in project.order]
        self.capacity = [floor((p.max_total_height_mm-p.base_height_mm+1e-8)/h)
                         for h in self.heights]
        self.poses, self.volumes = [], []
        files = {}
        for i, row in enumerate(project.order):
            control.checkpoint()
            if row.bundle.mode == "polygonal":
                self.capacity[i] = min(1, self.capacity[i])
            poses, volume = _options(row, i, p.base_height_mm, files)
            self.poses.append(poses)
            self.volumes.append(volume)
        self.groups = list(requirements(project).values())
        self.groups.extend({i: 1} for i, row in enumerate(project.order) if not row.kit)
        self.checks = 0
        self._zones = {}

    def _translated(self, option, x, y):
        # Each original pose identifies one immutable zone within this search.
        key = option.pose, x, y
        if key not in self._zones:
            if len(self._zones) >= 512:
                self._zones.clear()
            self._zones[key] = affinity.translate(option.zone, x, y)
        return self._zones[key]

    def place(self, i, columns, seed, *, compact=False):
        if len(columns) >= 96:
            raise _BudgetReached
        free = self.width*self.depth - sum(c.zone.area for c in columns)
        if self.poses[i][0].zone.area > free + 1e-7:
            return None
        poses = self.poses[i]
        if not columns:
            seed %= len(poses)
            poses = poses[seed:] + poses[:seed]
        for option in poses:
            self.control.checkpoint()
            contacts = _contacts(option.zone, columns, self.width, self.depth)
            if compact:
                # Try open notches before consuming an empty deck rectangle.
                _, _, w, h = option.bounds
                contacts.sort(key=lambda pt: not any(
                    pt[0] < c and pt[1] < d and pt[0]+w > a and pt[1]+h > b
                    for a, b, c, d in (col.bounds for col in columns)))
            for x, y in contacts:
                self.checks += 1
                if self.checks > 4000:
                    raise _BudgetReached
                self.control.checkpoint()
                zone = self._translated(option, x, y)
                if not _overlaps(zone, columns):
                    return replace(option, pose=replace(option.pose, x=x, y=y), zone=zone)
        return None

    def fill(self, columns, i, need, seed):
        if self.capacity[i] <= 0:
            return False
        for k, col in enumerate(columns):
            if col.pose.item == i:
                take = min(need, self.capacity[i]-col.count)
                columns[k] = replace(col, count=col.count+take)
                need -= take
                if not need:
                    return True
        while need:
            col = self.place(i, columns, seed)
            if col is None:
                return False
            take = min(need, self.capacity[i])
            columns.append(replace(col, count=take))
            need -= take
        return True

    def place_level(self, i, placed, seed):
        """Use actual top elevations. Taller neighbours still obstruct the next level."""
        p = self.project.pallet
        floor_z = round(p.base_height_mm, 9)
        threshold = self.project.optimization.minimum_support_percent / 100
        tops = [round(c.pose.z + self.heights[c.pose.item], 9) for c in placed]
        options = self.poses[i]
        if not placed:
            first = seed % len(options)
            options = options[first:] + options[:first]
        levels = [floor_z] if self.project.order[i].bundle.mode == "polygonal" else sorted({floor_z, *tops})
        for z in levels:
            self.control.checkpoint()
            end = round(z + self.heights[i], 9)
            if end > p.max_total_height_mm + 1e-8:
                break
            obstacles = [c for c, top in zip(placed, tops) if c.pose.z < end and top > z]
            free = self.width*self.depth - sum(c.zone.area for c in obstacles)
            if free + 1e-7 < options[0].zone.area:
                continue
            bases = [c for c, top in zip(placed, tops) if top == z]
            support = None
            if z != floor_z:
                support = union_all([c.material for c in bases])
                if support.area + 1e-7 < threshold*options[0].material.area:
                    continue
            best, contact = None, 0.
            for option in options:
                self.control.checkpoint()
                points = _contacts(option.zone, obstacles + bases, self.width, self.depth)
                for x, y in points:
                    self.checks += 1
                    if self.checks > 4000:
                        raise _BudgetReached
                    self.control.checkpoint()
                    zone = self._translated(option, x, y)
                    if _overlaps(zone, obstacles):
                        continue
                    material = affinity.translate(option.material, x, y)
                    ratio = 1. if support is None else material.intersection(support).area/material.area
                    if ratio <= contact or ratio + 1e-9 < threshold:
                        continue
                    pose = replace(option.pose, x=x, y=y, z=z)
                    best = Column(pose, zone, 1, material)
                    contact = ratio
                    if ratio >= 1-1e-9:
                        return best
            if best is not None:
                return best
        return None

    def fill_levels(self, placed, i, need, seed):
        for _ in range(need):
            if len(placed) >= 256:
                raise _BudgetReached
            piece = self.place_level(i, placed, seed)
            if piece is None:
                return False
            placed.append(piece)
        return True

    def expand(self, columns):
        p = self.project.pallet
        dx = (p.length_mm-max(c.zone.bounds[2] for c in columns)-min(c.pose.x for c in columns))/2
        dy = (p.width_mm-max(c.zone.bounds[3] for c in columns)-min(c.pose.y for c in columns))/2
        items = []
        for col in columns:
            pos = col.pose
            for level in range(col.count):
                self.control.checkpoint()
                items.append(replace(pos, x=pos.x+dx, y=pos.y+dy,
                                     z=pos.z+level*self.heights[pos.item]))
        return sorted(items, key=lambda pos: pos.z)

    def run(self, seed, reverse, fill):
        auto = self.project.auto_quantity
        remaining = [row.quantity for row in self.project.order]
        pallets = []
        groups = sorted(self.groups, key=lambda g: sum(self.volumes[i]*n for i, n in g.items()),
                        reverse=not reverse)
        while True:
            columns = []
            for group in groups:
                ids = sorted(group, key=lambda i: self.volumes[i], reverse=not reverse)
                while auto or all(remaining[i] >= group[i] for i in ids):
                    self.control.checkpoint()
                    trial = columns.copy()
                    if not all(fill(trial, i, group[i], seed) for i in ids):
                        break
                    # Commit only a complete kit, including its proportions.
                    columns = trial
                    if not auto:
                        for i in ids:
                            remaining[i] -= group[i]
            if not columns:
                break
            pallets.append(self.expand(columns))
            if auto or not any(remaining):
                break
        return pallets, remaining

    def score(self, pallets, rest):
        if self.project.auto_quantity:
            primary = (round(sum(self.volumes[p.item] for layer in pallets for p in layer), 5),)
        else:
            heights = [max(p.z+self.heights[p.item] for p in layer) for layer in pallets]
            primary = -sum(rest), -len(pallets), -max(heights, default=0), -sum(heights)
        return (*primary, -footprint_area(self.project, pallets, self.control))


def _pair_grid(search, first=0, second=1):
    """Find a compact repeating pair by aligning vertices of two exclusion zones."""
    best = None
    most = 0
    footprint = float("inf")
    checks = 0
    for a in search.poses[first]:
        _, _, ax, ay = a.zone.bounds
        for b in search.poses[second]:
            search.control.checkpoint()
            _, _, bx, by = b.zone.bounds
            area = a.zone.area + b.zone.area
            offsets = {(x-u, y-v) for x, y in _vertices(a.zone) for u, v in _vertices(b.zone)}
            candidates = []
            for x, y in offsets:
                # The pair must exploit an open cutout, otherwise the envelope search suffices.
                if x >= ax or x <= -bx or y >= ay or y <= -by:
                    continue
                w = max(ax, x+bx) - min(0, x)
                h = max(ay, y+by) - min(0, y)
                if w*h + 1e-8 < area:
                    continue
                nx = floor((search.width+1e-8)/w)
                ny = floor((search.depth+1e-8)/h)
                if nx*ny > most or (nx*ny == most > 0 and w*h < footprint-1e-8):
                    candidates.append((-nx*ny, w*h, x, y, nx, ny, w, h))
            for negative_count, _, x, y, nx, ny, w, h in sorted(candidates):
                if checks >= 256 or -negative_count < most or (
                        -negative_count == most and w*h >= footprint-1e-8):
                    break
                checks += 1
                search.control.checkpoint()
                shifted = affinity.translate(b.zone, x, y)
                if a.zone.intersection(shifted).area > 1e-8:
                    continue
                most = nx*ny
                footprint = w*h
                best = (nx, ny, w, h, (replace(a.pose, x=max(0, -x), y=max(0, -y)),
                                      replace(b.pose, x=max(0, x), y=max(0, y))))
                if footprint <= area+1e-8 and (most+1)*area > search.width*search.depth + 1e-8:
                    return best
                break
    return best


def _axis_grids(search, first=0, second=1):
    """Combine contacts on different edges, including corners with no shared vertex."""
    from collections import Counter
    from itertools import product

    def shifts(points, axis, span, size):
        # Bound the cross product on curved profiles. Straight sides tend to
        # contribute the same coordinate repeatedly.
        counts = Counter(pt[axis] for pt in points if -size < pt[axis] < span)
        return sorted(counts, key=lambda x: (-counts[x], abs(x), x))[:12]

    found = set()
    for a, b in product(search.poses[first], search.poses[second]):
        search.control.checkpoint()
        ax, ay = a.zone.bounds[2:]
        bx, by = b.zone.bounds[2:]
        area = a.zone.area + b.zone.area
        if max(ax, bx) > search.width+1e-8 or max(ay, by) > search.depth+1e-8:
            continue
        contacts = [(x-u, y-v) for x, y in _vertices(a.zone) for u, v in _vertices(b.zone)]
        aligned = set(contacts)
        candidates = []
        for x, y in product(shifts(contacts, 0, ax, bx), shifts(contacts, 1, ay, by)):
            if (x, y) in aligned:
                continue
            w = max(ax, x+bx) - min(0, x)
            h = max(ay, y+by) - min(0, y)
            nx, ny = floor((search.width+1e-8)/w), floor((search.depth+1e-8)/h)
            if nx and ny and w*h+1e-8 >= area and (w, h) not in found:
                candidates.append((-nx*ny, w*h, x, y, nx, ny, w, h))
        for _, _, x, y, nx, ny, w, h in sorted(candidates)[:8]:
            search.control.checkpoint()
            if a.zone.intersection(affinity.translate(b.zone, x, y)).area > 1e-8:
                continue
            found.add((w, h))
            yield nx, ny, w, h, (replace(a.pose, x=max(0, -x), y=max(0, -y)),
                                 replace(b.pose, x=max(0, x), y=max(0, y)))
            if len(found) >= 6:
                return
            break


def _turn_block(search, poses, h):
    # Rotate the entire block about its cell, preserving physical flips.
    turned = []
    for pose in poses:
        b = search.project.order[pose.item].bundle
        height = b.box_length_mm if pose.rotated else b.box_width_mm
        angle = (int(pose.rotated) + 2*int(pose.half_turned) + 1) % 4
        turned.append(replace(pose, x=h-pose.y-height, y=pose.x,
                              rotated=bool(angle % 2), half_turned=angle >= 2))
    return turned


def _compatible(search, i, j):
    a, b = search.project.order[i], search.project.order[j]
    return (search.heights[i] == search.heights[j] and a.kit == b.kit
            and (not a.kit or ((a.per_kit or 1) == (b.per_kit or 1) and a.quantity == b.quantity)))


def _extend_blocks(search, grids, selected):
    """Fit one more item inside a block's bounds without entering closed holes."""
    checked = 0
    found = set()
    for grid in grids:
        nx, ny, width, height, poses = grid
        ids = tuple(p.item for p in poses)
        free = width*height - sum(search.poses[k][0].zone.area for k in ids)
        if free <= 1e-8:
            continue
        columns = []
        for pose in poses:
            origin = replace(pose, x=0, y=0)
            option = next(col for col in search.poses[pose.item] if col.pose == origin)
            columns.append(replace(option, zone=affinity.translate(option.zone, pose.x, pose.y)))
        for k in selected:
            key = (frozenset((*ids, k)), width, height)
            if k in ids or key in found or not _compatible(search, ids[0], k):
                continue
            if search.poses[k][0].zone.area > free + 1e-8:
                continue
            for option in search.poses[k]:
                search.control.checkpoint()
                for x, y in _contacts(option.zone, columns, width, height):
                    if checked >= 1536:
                        return
                    checked += 1
                    search.control.checkpoint()
                    zone = affinity.translate(option.zone, x, y)
                    if any(zone.intersection(col.zone).area > 1e-8 for col in columns):
                        continue
                    found.add(key)
                    yield nx, ny, width, height, (*poses, replace(option.pose, x=x, y=y))
                    break
                if key in found:
                    break


def _multi_pairs(search):
    """Compare complete orders using compatible pairs and triples."""
    from itertools import combinations, islice

    project = search.project
    rows = project.order
    if len(rows) < 3:
        return
    # Prefer frequently repeated items with large open cutouts.
    def priority(i):
        zone = search.poses[i][0].zone
        copies = search.capacity[i] if project.auto_quantity else rows[i].quantity
        return (zone.envelope.area-zone.area)*copies, zone.area*copies

    priorities = [priority(i) for i in range(len(rows))]
    selected = sorted(range(len(rows)), key=priorities.__getitem__, reverse=True)[:12]
    options = []
    for i, j in combinations(selected, 2):
        if not _compatible(search, i, j):
            continue
        if priorities[i][0] <= 1e-8 and priorities[j][0] <= 1e-8:
            continue
        options.append((i, j))
    ranked = []
    for i, j in options[:12]:
        grid = _pair_grid(search, i, j)
        if grid is None:
            continue
        _, _, w, h, _ = grid
        if w*h >= sum(search.poses[k][0].zone.envelope.area for k in (i, j))-1e-8:
            continue
        occupied = sum(search.poses[k][0].zone.area for k in (i, j))
        ranked.append((1-occupied/(w*h), i, j, grid))
    ranked.sort()
    # Try each block alone and with other disjoint blocks. Check triples first
    # so a fully packed single pallet can terminate the search early.
    pairs = [grid for _, _, _, grid in ranked]
    triples = list(islice(_extend_blocks(search, pairs, selected), 12))
    seen = set()
    yield from _block_plans(search, triples + pairs, seen)

    # Keep the original plans available even if the extended search times out.
    if len(selected) >= 4:
        quads = list(islice(_extend_blocks(search, triples, selected), 12))
        yield from _block_plans(search, quads + triples + pairs, seen, len(quads))

    sizes = {(i, j, grid[2], grid[3]) for _, i, j, grid in ranked}
    alternatives = []
    for i, j in options[:12]:
        envelope = sum(search.poses[k][0].zone.envelope.area for k in (i, j))
        for grid in _axis_grids(search, i, j):
            w, h = grid[2:4]
            if (i, j, w, h) in sizes or w*h >= envelope-1e-8:
                continue
            alternatives.append(grid)
            break
    if alternatives:
        extra = list(islice(_extend_blocks(search, alternatives, selected), 12))
        larger = list(islice(_extend_blocks(search, extra, selected), 12)) if len(selected) >= 4 else []
        seeds = larger + extra + alternatives
        yield from _block_plans(search, seeds + triples + pairs, seen, len(seeds))


def _block_plans(search, blocks, seen, seed_count=None):
    """Compare new blocks alone and together with disjoint compatible blocks."""
    for seed in blocks[:seed_count]:
        used = {pose.item for pose in seed[-1]}
        chosen = [seed]
        for grid in blocks:
            ids = {pose.item for pose in grid[-1]}
            if used.isdisjoint(ids):
                chosen.append(grid)
                used.update(ids)
        key = frozenset((grid[2], grid[3], tuple(p.item for p in grid[-1])) for grid in chosen)
        if len(chosen) > 1 and key not in seen:
            seen.add(key)
            yield _pack_blocks(search, chosen)
        yield _pack_blocks(search, [seed])


def _pack_blocks(search, grids):
    """Pack temporary rectangles, then restore original item IDs and orientations."""
    project = search.project
    rows = project.order
    remaining = [row.quantity for row in rows]
    blocks, layouts, deck_only = [], [], []
    for _, _, w, h, poses in grids:
        ids = [pose.item for pose in poses]
        i = ids[0]
        count = min(remaining[k] for k in ids)
        for k in ids:
            remaining[k] = 0 if project.auto_quantity else remaining[k]-count
        if any(rows[k].bundle.mode == "polygonal" for k in ids):
            deck_only.append(len(blocks))
        bundle = replace(rows[i].bundle, mode="rectangular", dxf_source=None, box_length_mm=w, box_width_mm=h)
        blocks.append(replace(rows[i], bundle=bundle, quantity=count, box_quantity=0))
        layouts.append((poses, _turn_block(search, poses, h)))

    singles = [i for i, qty in enumerate(remaining) if qty]
    blocks.extend(replace(rows[i], quantity=remaining[i]) for i in singles)
    packed, left = _pack_group(replace(project, order=blocks), control=search.control,
                               template=(), extra_deck_only=deck_only)
    search.control.checkpoint()
    rest = [0]*len(rows)
    for (poses, _), qty in zip(layouts, left):
        for pose in poses:
            rest[pose.item] += qty
    for i, qty in zip(singles, left[len(layouts):]):
        rest[i] += qty
    pallets = []
    for pallet in packed:
        expanded = []
        for n, pos in enumerate(pallet):
            if n % 256 == 0:
                search.control.checkpoint()
            if pos.item < len(layouts):
                for piece in layouts[pos.item][pos.rotated]:
                    expanded.append(replace(piece, x=pos.x+piece.x, y=pos.y+piece.y, z=pos.z))
            else:
                expanded.append(replace(pos, item=singles[pos.item-len(layouts)]))
        pallets.append(expanded)
    return pallets, [row.quantity for row in rows] if project.auto_quantity else rest


def _edge_slots(search, grid):
    """Try both assignments of the free corner. Never share space between strips."""
    nx, ny, w, h, poses = grid
    width, depth = nx*w, ny*h
    right, top = search.width-width, search.depth-depth
    if max(right, top) < 1e-8:
        return

    turned = _turn_block(search, poses, h)
    patterns = [(h, w, turned)]
    if not search.project.order[0].kit:
        for options in search.poses:
            for option in options:
                _, _, a, b = option.zone.bounds
                if not any((a, b, option.pose.item) == (u, v, group[0].item)
                           for u, v, group in patterns if len(group) == 1):
                    patterns.append((a, b, [option.pose]))

    def fits(length, breadth):
        choices = {}
        for a, b, group in patterns:
            cols = floor((length+1e-8)/a)
            rows = floor((breadth+1e-8)/b)
            key = tuple(p.item for p in group)
            if cols*rows > choices.get(key, (0,))[0]:
                choices[key] = (cols*rows, cols, a, b, group)
        return list(choices.values()) or [(0, 0, 0, 0, ())]

    seen = set()
    for side_depth, top_width in ((depth, search.width), (search.depth, width)):
        for side in fits(right, side_depth):
            for upper in fits(top_width, top):
                counts = [0, 0]
                for count, _, _, _, group in (side, upper):
                    for pose in group:
                        counts[pose.item] += count
                if not any(counts) or tuple(counts) in seen:
                    continue
                seen.add(tuple(counts))
                extra = [[], []]
                for (count, cols, a, b, group), x, y in ((side, width, 0), (upper, 0, depth)):
                    for k in range(count):
                        if k % 256 == 0:
                            search.control.checkpoint()
                        row, col = divmod(k, cols)
                        for pose in group:
                            extra[pose.item].append(replace(pose, x=x+col*a+pose.x, y=y+row*b+pose.y))
                yield extra


def _pair_clearance(search, zone, opposite, limit):
    """Find a safe vertical offset for two diagonal copies of the larger profile."""
    if zone.intersection(opposite).area <= 1e-8:
        return 0.
    # At limit the bounding boxes touch. Retain the tested safe end even
    # for concave profiles with several disconnected ranges of valid offsets.
    low, high = 0., limit
    while high-low > 1e-5:
        search.control.checkpoint()
        mid = (low+high)/2
        if zone.intersection(affinity.translate(opposite, yoff=mid)).area > 1e-8:
            low = mid
        else:
            high = mid
    return high


def _opposed_pairs(search, repeat=False):
    """Place two copies of a pair in opposite corners, parallel or turned."""
    from functools import lru_cache
    from itertools import product

    a, b = search.project.order
    if not search.project.auto_quantity and a.quantity != b.quantity:
        return
    if search.heights[0] != search.heights[1] or search.capacity[0] != search.capacity[1]:
        return
    best = None
    p = search.project.pallet
    offsets = {}
    @lru_cache(maxsize=64)
    def ranking(width, depth):
        fits = []
        for turn, w, h in ((False, width, depth), (True, depth, width)):
            if w <= search.width+1e-8 and h <= search.depth+1e-8:
                nx = floor((search.width+1e-8)/w) if repeat else 1
                ny = floor((search.depth+1e-8)/h) if repeat else 1
                fits.append((-nx*ny, max(0., w-p.length_mm, h-p.width_mm),
                             round(w, 3)*round(h, 3), turn, nx, ny))
        return min(fits, default=None)

    sizes = {id(col): col.zone.bounds[2:] for group in search.poses for col in group}
    for first, second, opposed in product(*search.poses, (False, True)):
        search.control.checkpoint()
        ax, ay = sizes[id(first)]
        bx, by = sizes[id(second)]
        width, depth = ax+bx, ay+by
        # A nonnegative clearance can only increase the envelope. Reject
        # impossible or strictly worse blocks before intersecting polygons.
        rank = ranking(width, depth)
        if rank is None or (best and rank[:3] > best[0][:3]):
            continue
        # Only the profile larger in both dimensions can meet its opposite.
        # Slide the shorter member up by the same amount to keep the two
        # unlike neighbours in contact on each side of the block.
        gap = 0.
        if (ax-bx)*(ay-by) > 0:
            larger = first if ax > bx else second
            key = (id(larger), width, depth, opposed)
            if key not in offsets:
                zone = larger.zone if larger is first else affinity.translate(second.zone, xoff=ax)
                if opposed:
                    other = affinity.rotate(zone, 180, origin=(width/2, depth/2))
                elif larger is first:
                    other = affinity.translate(zone, bx, by)
                else:
                    other = affinity.translate(zone, -ax, ay)
                clearance = _pair_clearance(search, zone, other, abs(ay-by))
                # Bisection returns the safe end, which can miss an exact
                # grid fit by microns. Test the actual pitch before accepting it.
                if clearance:
                    for side in (search.width, search.depth):
                        copies = floor(side/(depth+clearance)) + 1
                        pitch_gap = side/copies-depth
                        if 0 <= pitch_gap < clearance <= pitch_gap+1e-5:
                            shifted = affinity.translate(other, yoff=pitch_gap)
                            if zone.intersection(shifted).area <= 1e-8:
                                clearance = pitch_gap
                offsets[key] = clearance
            gap = offsets[key]
            depth += gap
            if gap:
                rank = ranking(width, depth)
                if rank is None:
                    continue
        count, overhang, area, turn, nx, ny = rank
        # Preserve the original symmetric layout for unshifted ties.
        score = (count, overhang, area, first.pose.flipped + second.pose.flipped,
                 opposed if gap else not opposed)
        if best and score >= best[0]:
            continue
        y1, y2 = (0., gap) if ay >= by else (gap, 0.)
        bottom = (replace(first.pose, y=y1), replace(second.pose, x=ax, y=y2))
        top = (replace(first.pose, x=bx, y=by+y2, half_turned=first.pose.half_turned ^ opposed),
               replace(second.pose, y=ay+y1, half_turned=second.pose.half_turned ^ opposed))
        if turn:
            bottom = _turn_block(search, bottom, depth)
            top = _turn_block(search, top, depth)
            width, depth = depth, width
        best = score, (nx, ny, width, depth, bottom), top
    if best and (not repeat or best[0][0] < -1):
        return _repeat_grid(search, best[1], ((), ()), partners=best[2])


def _can_pair(search):
    project = search.project
    if len(project.order) != 2 or min(search.capacity) < 1:
        return
    a, b = project.order
    if not any(row.bundle.mode in ("polygonal", "polygonal_stack") for row in (a, b)):
        return
    if not project.auto_quantity and min(a.quantity, b.quantity) < 2:
        return
    if a.kit or b.kit:
        if (a.kit != b.kit or max(a.per_kit, b.per_kit) > 1
                or (not project.auto_quantity and a.quantity != b.quantity)):
            return
    return True


def _extra_pairs(search):
    if not _can_pair(search):
        return
    a, b = search.project.order
    if (search.project.auto_quantity or min(a.quantity, b.quantity) >= 4) and (
            4*sum(group[0].zone.area for group in search.poses) <= search.width*search.depth+1e-7):
        repeated = _opposed_pairs(search, repeat=True)
        if repeated:
            yield repeated
    for grid in _axis_grids(search):
        yield _repeat_grid(search, grid, ((), ()))
        for extra in _edge_slots(search, grid):
            yield _repeat_grid(search, grid, extra)


def _paired_layers(search):
    if not _can_pair(search):
        return
    diagonal = _opposed_pairs(search)
    grid = _pair_grid(search)
    if grid is None:
        return diagonal
    best = _repeat_grid(search, grid, ((), ()))
    for extra in _edge_slots(search, grid):
        candidate = _repeat_grid(search, grid, extra)
        if search.score(*candidate) > search.score(*best):
            best = candidate
    if diagonal and search.score(*diagonal) > search.score(*best):
        return diagonal
    return best


def _repeat_grid(search, grid, extra, partners=None):
    project = search.project
    a, b = project.order
    nx, ny, w, h, poses = grid
    cells = nx*ny*(2 if partners else 1)
    sizes = [cells + len(slots) for slots in extra]
    p = project.pallet
    # Keep both members of a kit together, even with different bundle heights.
    capacities = [min(search.capacity)]*2 if a.kit else search.capacity
    remaining = ([sizes[i]*c for i, c in enumerate(capacities)] if project.auto_quantity
                 else [a.quantity, b.quantity])
    pallets = []
    while any(remaining):
        pallet = []
        for i, pose in enumerate(poses):
            count = min(remaining[i], sizes[i]*capacities[i])
            for k in range(count):
                if k % 256 == 0:
                    search.control.checkpoint()
                level, cell = divmod(k, sizes[i])
                if cell < cells:
                    base = partners[i] if partners and cell % 2 else pose
                    row, col = divmod(cell//2 if partners else cell, nx)
                    slot = replace(base, x=col*w+base.x, y=row*h+base.y)
                else:
                    slot = extra[i][cell-cells]
                pallet.append(replace(slot, z=pose.z+level*search.heights[i]))
            remaining[i] -= count
        # Centre the actual occupied bounds, including the partial final pallet.
        xmax = ymax = 0
        for pos in pallet:
            bundle = project.order[pos.item].bundle
            length, width = bundle.box_length_mm, bundle.box_width_mm
            if pos.rotated:
                length, width = width, length
            xmax, ymax = max(xmax, pos.x+length), max(ymax, pos.y+width)
        dx = (p.length_mm-xmax-min(pos.x for pos in pallet))/2
        dy = (p.width_mm-ymax-min(pos.y for pos in pallet))/2
        pallets.append([replace(pos, x=pos.x+dx, y=pos.y+dy)
                        for pos in sorted(pallet, key=lambda pos: pos.z)])
    return pallets, [a.quantity, b.quantity] if project.auto_quantity else remaining


def _merge_tails(search, pallets, companion_index):
    """Try one shared pallet without changing any full contour pallets."""
    from optimization.mixed_support import MaterialSupport

    project, control = search.project, search.control
    counts = Counter(pos.item for pos in pallets[companion_index] + pallets[-1])
    ids = sorted(counts)
    rows = [replace(project.order[i], quantity=counts[i], box_quantity=0) for i in ids]
    packed, left = _pack_group(replace(project, order=rows), control=control, template=())
    if len(packed) != 1 or any(left):
        return
    merged = [replace(pos, item=ids[pos.item]) for pos in packed[0]]
    # The envelope packer can put a rectangle above a cutout in the DXF.
    contact = MaterialSupport(project, control).minimum(merged)
    if contact and contact[0]*100 + 1e-7 < project.optimization.minimum_support_percent:
        return
    pallets.pop(companion_index)
    pallets[-1] = merged


def _dense_layers(search, index, incumbent):
    """Reuse the single-product nesting search, reserving columns for other products."""
    project, control = search.project, search.control
    p = project.pallet
    row = project.order[index]
    b = row.bundle
    geometry = import_dxf(b.dxf_source).candidates[b.dxf_candidate_index].geometry
    if p.max_total_height_mm <= p.base_height_mm or (
            (p.length_mm+2*p.max_overhang_mm)*(p.width_mm+2*p.overhang_y)
            / Polygon(geometry.exterior).area >= 25001):
        return
    ids = [i for i in range(len(project.order)) if i != index]
    others, rest = [], [0]*len(project.order)
    if ids:
        subset = replace(project, order=[project.order[i] for i in ids])
        packed, left = _pack_group(subset, control=control, template=())
        for i, qty in zip(ids, left):
            rest[i] = qty
        others = [[replace(pos, item=ids[pos.item]) for pos in pallet] for pallet in packed]

        # These pallets cannot move in this strategy. Skip expensive single-shape
        # nesting if their footprint already rules out a lower one-pallet plan.
        if incumbent[:2] == (0, -1) and len(others) == 1 and not any(rest):
            target = -incumbent[2]
            if any(pos.z+search.heights[pos.item] >= target for pos in others[0]):
                return
            levels = min(search.capacity[index], max(0, ceil((target-p.base_height_mm)/b.bundle_height_mm)-1))
            occupied = sum(project.order[pos.item].bundle.box_length_mm *
                           project.order[pos.item].bundle.box_width_mm
                           for pos in others[0] if pos.z == p.base_height_mm)
            if not levels or occupied + ceil(row.quantity/levels)*search.poses[index][0].zone.area > (
                    search.width*search.depth + 1e-7):
                return

    variants = optimize_polygonal(
        geometry=geometry, control=control, mirror_enabled=b.mirror_enabled, pallet_length_mm=p.length_mm,
        pallet_width_mm=p.width_mm, max_overhang_mm=p.max_overhang_mm, width_overhang_mm=p.width_overhang_mm,
        base_height_mm=p.base_height_mm, max_total_height_mm=p.max_total_height_mm,
        bundle_height_mm=b.bundle_height_mm, boxes_per_bundle=b.boxes_per_bundle,
        objective=project.optimization.objective)
    if not variants:
        return
    variant = variants[0]
    dx, dy = variant.display_offset()
    # Repeating the same columns guarantees full support even on the last partial level.
    remaining = row.quantity
    pallets = []
    capacity = search.capacity[index]
    for n in range(len(others) + 1):
        companion = others[n] if n < len(others) else []
        if not remaining:
            pallets.extend(others[n:])
            break
        obstacles = []
        for pos in companion:
            item = project.order[pos.item].bundle
            a, c = item.box_length_mm, item.box_width_mm
            if pos.rotated:
                a, c = c, a
            obstacles.append((pos.x, pos.y, pos.x+a, pos.y+c))
        available = []
        for slot in variant.placements:
            control.checkpoint()
            if not any(slot.x_mm+dx < right-1e-8 and slot.right+dx > x+1e-8
                       and slot.y_mm+dy < back-1e-8 and slot.top+dy > y+1e-8
                       for x, y, right, back in obstacles):
                available.append(slot)
        if project.auto_quantity:
            remaining = capacity*len(available)
        while remaining or companion:
            control.checkpoint()
            pallet = list(companion)
            for k in range(min(remaining, capacity*len(available))):
                if k % 256 == 0:
                    control.checkpoint()
                level, col = divmod(k, len(available))
                slot = available[col]
                pallet.append(Placement(index, slot.x_mm+dx, slot.y_mm+dy,
                                        p.base_height_mm+level*b.bundle_height_mm,
                                        slot.rotated, slot.half_turned, slot.flipped))
                remaining -= 1
            pallets.append(pallet)
            if companion:
                break
    if (not project.auto_quantity and others and len(pallets) > len(others)
            and len(pallets[-1]) < capacity * len(variant.placements)):
        _merge_tails(search, pallets, len(others) - 1)
    rest[index] = row.quantity if project.auto_quantity else remaining
    return pallets, rest


def _minimum_height_reached(search, pallets, rest):
    """For equal heights, one fewer level must hold all occupied zones to improve."""
    if search.project.auto_quantity or len(pallets) != 1 or any(rest) or len(set(search.heights)) != 1:
        return False
    top = max(p.z for p in pallets[0])
    lower_levels = round((top-search.project.pallet.base_height_mm) / search.heights[0])
    area = sum(row.quantity*poses[0].zone.area
               for row, poses in zip(search.project.order, search.poses))
    return area > lower_levels*search.width*search.depth + 1e-7


def compare_contours(project, pallets, rest, control):
    """Keep the original feasible plan when the bounded alternative cannot improve it."""
    if control.stop_reason:
        return pallets, rest
    try:
        search = _Search(project, control)
        best = search.score(pallets, rest)
        # Both contour strategies guarantee the support threshold by construction.
        # Audit the original envelope plan lazily, only for a tie.
        baseline = True
        for candidate in _multi_pairs(search):
            score = search.score(*candidate)
            if score <= best:
                continue
            # A bounding rectangle can hide a void under the next level.
            from optimization.mixed_support import MaterialSupport
            audit = MaterialSupport(project, control)
            minimum = project.optimization.minimum_support_percent
            if any(contact and contact[0]*100 + 1e-7 < minimum
                   for contact in (audit.minimum(p) for p in candidate[0])):
                continue
            pallets, rest = candidate
            best, baseline = score, False
            if _minimum_height_reached(search, pallets, rest):
                return pallets, rest
        paired = _paired_layers(search)
        if paired and search.score(*paired) > best:
            pallets, rest = paired
            best = search.score(*paired)
            baseline = False
            if _minimum_height_reached(search, pallets, rest):
                return pallets, rest
        for candidate in _extra_pairs(search):
            score = search.score(*candidate)
            if score > best:
                pallets, rest = candidate
                best, baseline = score, False
                if _minimum_height_reached(search, pallets, rest):
                    return pallets, rest
        if not any(row.kit for row in project.order) and (not project.auto_quantity or len(project.order) == 1):
            for i, row in enumerate(project.order):
                if (row.bundle.mode not in ("polygonal", "polygonal_stack")
                        or search.capacity[i] <= 0
                        or (not project.auto_quantity and row.quantity < 2)):
                    continue
                candidate = _dense_layers(search, i, best)
                if candidate and search.score(*candidate) > best:
                    best = search.score(*candidate)
                    pallets, rest = candidate
                    baseline = False
        strategies = [search.fill]
        if max(search.capacity) >= 2:
            strategies.append(search.fill_levels)
        for fill in strategies:
            search.checks = 0
            try:
                for seed in range(max(map(len, search.poses))):
                    for reverse in (False, True):
                        candidate = search.run(seed, reverse, fill)
                        score = search.score(*candidate)
                        if score[:-1] == best[:-1] and baseline:
                            from optimization.mixed_support import MaterialSupport
                            audit = MaterialSupport(project, control)
                            minimum = project.optimization.minimum_support_percent
                            below = any(contact and contact[0]*100 + 1e-7 < minimum
                                        for contact in (audit.minimum(p) for p in pallets))
                            baseline = False
                            if below:
                                pallets, rest = candidate
                                best = score
                        if score > best:
                            baseline = False
                            best = score
                            pallets, rest = candidate
            except _BudgetReached:
                continue
    except SearchStopped:
        if control.cancelled:
            raise
    return pallets, rest
