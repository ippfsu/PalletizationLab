"""First collision on a horizontal or vertical translation of polygonal zones."""
import numpy as np
from shapely import orient_polygons


def _edges(shape, dx, dy, facing):
    # Rotate coordinates so travel is always to the right. With a CCW ring
    # the leading edges go up and the opposing edges go down.
    points = np.asarray(orient_polygons(shape).exterior.coords)
    u = points[:, 0]*dx + points[:, 1]*dy
    v = points[:, 1]*dx - points[:, 0]*dy
    use = np.diff(v)*facing > 0
    slope = np.diff(u)[use] / np.diff(v)[use]
    return (np.minimum(v[1:], v[:-1])[use], np.maximum(v[1:], v[:-1])[use],
            u[:-1][use], v[:-1][use], slope)


def first_contact(moving, obstacles, envelope, dx, dy):
    """Stop at a positive-area collision, allowing sliding along a shared edge."""
    if abs(dx) + abs(dy) != 1 or dx*dy:
        raise ValueError("Выберите направление вдоль X или Y.")
    x0, y0, x1, y1 = moving.bounds
    a, b, c, d = envelope.bounds
    distance = {(1, 0): c-x1, (-1, 0): x0-a, (0, 1): d-y1, (0, -1): y0-b}[dx, dy]
    leading = _edges(moving, dx, dy, 1)
    for fixed in obstacles:
        left, bottom, right, top = fixed.bounds
        if (right <= x0 + min(0, dx*distance) or left >= x1 + max(0, dx*distance)
                or top <= y0 + min(0, dy*distance) or bottom >= y1 + max(0, dy*distance)):
            continue
        if moving.intersection(fixed).area > 1e-8:
            raise ValueError("Сначала устраните пересечение выбранных пачек с соседями.")
        lo, hi, x, y, slope = _edges(fixed, dx, dy, -1)
        for start, end, u, v, k in zip(*leading):
            low = np.maximum(start, lo)
            high = np.minimum(end, hi)
            # Separation is linear over the common span, so one endpoint
            # attains its minimum even on sloped edges of a concave cutout.
            at = np.where(slope >= k, low, high)
            gap = x + (at-y)*slope - (u + (at-v)*k)
            valid = (high > low) & (gap >= -1e-8)
            if valid.any():
                distance = min(distance, float(gap[valid].min()))
    return max(0., distance)
