"""Translation obstacles for pairs of identical flat bundles."""

import numpy as np
import shapely as sh


def _matrix(p):
    # Column-vector transform, flip around X before turning around Z.
    m = np.array([[0, -1], [1, 0]]) if p.rotated else np.eye(2, dtype=int)
    if p.flipped:
        m[:, 1] *= -1
    return -m if p.half_turned else m


def _obstacle(profile, relative, centre, checkpoint):
    """Union of convex triangle differences, centred on the two bounding boxes."""
    triangles = sh.constrained_delaunay_triangles(profile)
    a = sh.get_coordinates(triangles).reshape(-1, 4, 2)[:, :3]
    a = a - centre
    b = a @ np.array(relative).reshape(2, 2).T
    chunks = []
    for i in range(0, len(a), 12):
        checkpoint()
        delta = a[i:i+12, None, :, None, :] - b[None, :, None, :, :]
        pieces = sh.convex_hull(sh.multipoints(delta.reshape(-1, 9, 2)))
        chunks.append(sh.union_all(pieces))
    return sh.union_all(chunks).boundary


def contacts(profile, poses, width, height, control):
    """Reuse at most eight relative orientations for every pair of absolute poses."""
    centre = np.array(profile.bounds[2:]) / 2
    if sh.geos_version < (3, 10, 0):
        return
    # Limit the quadratic triangle product. Only proposals use this approximation.
    if len(profile.exterior.coords) > 180:
        tolerance = max(profile.bounds) * 1e-6
        for _ in range(20):
            simplified = profile.simplify(tolerance, preserve_topology=True)
            if len(simplified.exterior.coords) <= 180:
                profile = simplified
                break
            tolerance *= 2
        else:
            return
    cache = {}
    for i, (a, p) in enumerate(poses):
        control.progress(85, "Поиск контактов по границам запретных областей")
        rotation = _matrix(p)
        for b, q in poses[i:]:
            sizes = np.array([[p.length_mm, p.width_mm], [q.length_mm, q.width_mm]])
            mean = sizes.mean(axis=0)
            limit = np.minimum(mean, [width, height] - mean)
            if np.any(limit < 0):
                continue
            relative = tuple((rotation.T @ _matrix(q)).ravel())
            if relative not in cache:
                cache[relative] = _obstacle(profile, relative, centre, control.checkpoint)
            boundary = cache[relative]
            # Breakpoints of the bounding area and limits imposed by the pallet.
            radius = float(max(profile.bounds)*3)
            lines = []
            for axis, (edge, change) in enumerate(zip(limit, abs(sizes[0]-mean))):
                for v in {edge, -edge, change, -change}:
                    line = np.array([[v, -radius], [v, radius]])
                    lines.append((line[:, ::-1] if axis else line) @ rotation)
            points = sh.get_coordinates([boundary, boundary.intersection(sh.MultiLineString(lines))])
            shifts = points @ rotation.T
            shifts = shifts[(abs(shifts) <= limit + 1e-8).all(axis=1)]
            for x, y in np.unique(np.round(shifts + sizes[0]-mean, 8), axis=0):
                control.checkpoint()
                w = round(max(p.length_mm, x+q.length_mm)-min(0, x), 8)
                h = round(max(p.width_mm, y+q.width_mm)-min(0, y), 8)
                count = 2 * int(width / w) * int(height / h)
                if count:
                    yield count, float(w), float(h), p, q, float(x), float(y), a, b
