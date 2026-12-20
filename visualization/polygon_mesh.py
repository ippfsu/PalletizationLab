"""Build watertight polygon-prism mesh data while preserving interior holes."""
from __future__ import annotations

from shapely.geometry import Polygon
from shapely import constrained_delaunay_triangles, orient_polygons

from optimization.search_control import continue_search


def polygon_prism_mesh_data(poly: Polygon, z0: float, z1: float, *, checkpoint=continue_search):
    """Return points, faces and boundary lines for one extruded polygon.

    Top and bottom are triangulated only inside the polygon. Side walls are
    generated only along exterior/interior rings, so holes remain open and
    internal triangulation edges are not rendered as physical edges.
    """
    if not isinstance(poly, Polygon) or poly.is_empty or not poly.is_valid:
        raise ValueError("Для 3D-сетки требуется корректный полигон.")
    if z1 <= z0:
        raise ValueError("Верхняя отметка должна быть выше нижней.")

    points: list[tuple[float, float, float]] = []
    index_by_key: dict[tuple[float, float, float], int] = {}
    faces: list[int] = []
    lines: list[int] = []

    def vertex(x: float, y: float, z: float) -> int:
        key = (float(x), float(y), float(z))
        if key not in index_by_key:
            index_by_key[key] = len(points)
            points.append(key)
        return index_by_key[key]

    # A free Delaunay edge can cut through a notch. Discarding that triangle
    # also removes material. Constrain every ring and wind the caps outwards.
    poly = orient_polygons(poly)
    caps = orient_polygons(constrained_delaunay_triangles(poly))
    for tri in caps.geoms:
        checkpoint()
        coords = list(tri.exterior.coords)[:3]
        bottom = [vertex(x, y, z0) for x, y in coords]
        top = [vertex(x, y, z1) for x, y in coords]
        faces.extend((3, bottom[0], bottom[2], bottom[1]))
        faces.extend((3, top[0], top[1], top[2]))

    # Close the shell only along actual polygon boundaries (outer and holes).
    rings = [poly.exterior, *poly.interiors]
    for ring in rings:
        checkpoint()
        coords = list(ring.coords)
        ring_bottom = [vertex(x, y, z0) for x, y in coords]
        ring_top = [vertex(x, y, z1) for x, y in coords]
        for i in range(len(coords) - 1):
            j = i + 1
            faces.extend((4, ring_bottom[i], ring_bottom[j], ring_top[j], ring_top[i]))
        # Draw just the real contour at bottom and top; no triangulation lines.
        for ring_indices in (ring_bottom, ring_top):
            lines.extend((len(ring_indices), *ring_indices))

    return points, faces, lines
