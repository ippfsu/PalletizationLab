from pathlib import Path

import pytest
from shapely import Polygon, box, union_all

from geometry.dxf_importer import import_dxf
from optimization.polygonal import optimize_polygonal
from optimization.rectangular import RectPackingVariant
from optimization.search_control import SearchControl
from visualization.placement_transform import place_dxf_profile
from visualization.pallet_scene import prepare_pallet_scene


def solve(shape, w, h, limit=0):
    return optimize_polygonal(geometry=shape, pallet_length_mm=w, pallet_width_mm=h,
                              base_height_mm=10, max_total_height_mm=500,
                              bundle_height_mm=20, boxes_per_bundle=5, max_overhang_mm=limit)


@pytest.mark.parametrize("name,w,h", [("l_shape", 165, 90), ("u_shape", 170, 120)])
def test_contact_pair(name, w, h):
    shape = import_dxf(Path(__file__).parent / "fixtures" / (name+".dxf")).candidates[0].geometry
    best, baseline = solve(shape, w, h)
    assert best.total_bundles == 2 and baseline.total_bundles == 1
    assert best.layers == 1 and best.total_height_mm == 30
    assert best.display_metrics().fill_percent == pytest.approx(200*shape.area/(w*h))
    assert best.max_overhang_mm == 0
    a, b = [place_dxf_profile(shape, p, *best.display_offset()) for p in best.placements]
    assert box(0, 0, w, h).covers(a.union(b)) and a.intersection(b).area == 0


def test_holes_and_overhang():
    ring = box(0, 0, 10, 10).difference(box(2, 2, 8, 8))
    assert not solve(ring, 8, 10)
    v = solve(ring, 8, 10, 1)[0]
    assert v.fill_percent == pytest.approx(55)
    assert v.overhang_area_mm2 == pytest.approx(20)
    assert v.overhang_left_mm == v.overhang_right_mm == 1


def test_flip_roundtrip():
    shape = union_all([box(i, 0, i+1, h) for i, h in enumerate((2, 3, 1, 4))])
    v = solve(shape, 5, 5)[0]
    assert v.total_bundles == 2
    loaded = RectPackingVariant.from_dict(v.to_dict(compact=True))
    assert loaded.polygonal and sum(p.flipped for p in loaded.placements) == 1
    a, b = [place_dxf_profile(shape, p, *loaded.display_offset()) for p in loaded.placements]
    assert a.intersection(b).area == 0
    scene = prepare_pallet_scene(loaded, geometry=shape, control=SearchControl())
    assert scene.bundle_count == 2 and len(scene.batches) == 2 and "по контуру" in scene.caption


@pytest.mark.parametrize("shape", [
    box(0, 2, 3, 3).union(box(1, 0, 2, 2)),
    box(1, 0, 2, 3).union(box(0, 1, 3, 2)),
    Polygon([(0, 0), (3, 0), (2, 2), (0, 2)]),
    union_all([box(0, 0, 3, 1), box(0, 1, 2, 2), box(0, 2, 1, 3)]),
    box(0, 0, 5, 2).difference(box(1, 1, 2, 2)).difference(box(3, 1, 4, 2)),
], ids=["T", "cross", "trapezoid", "steps", "comb"])
def test_full_profiles(shape):
    best, *other = solve(shape, 12, 9)
    assert not other or best.total_bundles > other[0].total_bundles
    parts = [place_dxf_profile(shape, p, *best.display_offset()) for p in best.placements]
    material = union_all(parts)
    assert box(0, 0, 12, 9).covers(material)
    assert material.area == pytest.approx(len(parts)*shape.area)
    assert best.fill_percent == pytest.approx(100*material.area/108)
