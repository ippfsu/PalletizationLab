from shapely.geometry import Polygon, box
from shapely.ops import triangulate

from visualization.polygon_mesh import polygon_prism_mesh_data


def _triangle_cap_area(poly):
    return sum(t.area for t in triangulate(poly) if poly.covers(t))


def test_prism_caps_preserve_hole_area_and_add_only_boundary_walls():
    poly = Polygon(
        [(0, 0), (200, 0), (200, 160), (0, 160)],
        holes=[[(60, 50), (140, 50), (140, 110), (60, 110)]],
    )
    points, faces, lines = polygon_prism_mesh_data(poly, 10, 110)
    assert _triangle_cap_area(poly) == poly.area
    # 2 caps per triangle, plus 4-sided wall quads for exterior and hole rings.
    face_sizes = []
    i = 0
    while i < len(faces):
        n = faces[i]
        face_sizes.append(n)
        i += n + 1
    assert face_sizes.count(3) == 2 * len([t for t in triangulate(poly) if poly.covers(t)])
    assert face_sizes.count(4) == 8  # four outer edges + four hole edges
    assert len(lines) == 4 * 6  # exterior and hole, each at top and bottom
    assert points


def test_prism_without_holes_has_only_outer_side_walls():
    points, faces, lines = polygon_prism_mesh_data(box(0, 0, 100, 80), 0, 50)
    face_sizes = []
    i = 0
    while i < len(faces):
        n = faces[i]
        face_sizes.append(n)
        i += n + 1
    assert face_sizes.count(4) == 4
    assert len(lines) == 2 * 6
