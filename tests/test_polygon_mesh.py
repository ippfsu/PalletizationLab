from shapely.geometry import Polygon, box
from shapely import union_all
import pytest

from visualization.polygon_mesh import polygon_prism_mesh_data


def _check_caps(poly, points, faces, bottom, top):
    caps = {bottom: [], top: []}
    i = 0
    while i < len(faces):
        n = faces[i]
        if n == 3:
            vertices = [points[j] for j in faces[i+1:i+4]]
            z, = {v[2] for v in vertices}
            triangle = Polygon([v[:2] for v in vertices])
            assert triangle.exterior.is_ccw == (z == top)
            caps[z].append(triangle)
        i += n+1
    for triangles in caps.values():
        assert union_all(triangles).equals(poly)
        assert sum(t.area for t in triangles) == pytest.approx(poly.area)


@pytest.mark.parametrize("reverse", [False, True])
def test_deep_notch_preserves_thin_bridge(reverse):
    # The long edge across the bottom of the notch must remain intact.
    ring = [(0, 0), (50, 1), (100, 0), (100, 100), (95, 100),
            (95, 10), (5, 10), (5, 100), (0, 100)]
    poly = Polygon(ring[::-1] if reverse else ring)
    points, faces, _ = polygon_prism_mesh_data(poly, 0, 200)
    _check_caps(poly, points, faces, 0, 200)


def test_prism_caps_preserve_hole_area_and_add_only_boundary_walls():
    poly = Polygon(
        [(0, 0), (200, 0), (200, 160), (0, 160)],
        holes=[[(60, 50), (140, 50), (140, 110), (60, 110)]],
    )
    points, faces, lines = polygon_prism_mesh_data(poly, 10, 110)
    _check_caps(poly, points, faces, 10, 110)
    # 2 caps per triangle, plus 4-sided wall quads for exterior and hole rings.
    face_sizes = []
    i = 0
    while i < len(faces):
        n = faces[i]
        face_sizes.append(n)
        i += n + 1
    assert face_sizes.count(3) == 16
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
