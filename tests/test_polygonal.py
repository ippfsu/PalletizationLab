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


@pytest.mark.parametrize("name,w,h,counts", [
    ("l_shape", 1200, 800, [126, 120, 81]),
    ("u_shape", 1200, 1000, [125, 120, 110]),
    ("l_shape", 170, 160, [3, 2, 1]),
    ("u_shape", 210, 210, [4, 3]),
])
def test_mixed_strips_and_free_regions(name, w, h, counts):
    shape = import_dxf(Path(__file__).parent / "fixtures" / (name+".dxf")).candidates[0].geometry
    results = solve(shape, w, h)
    assert [v.total_bundles for v in results] == counts
    for result in results:
        loaded = RectPackingVariant.from_dict(result.to_dict(compact=True))
        parts = [place_dxf_profile(shape, p, *loaded.display_offset()) for p in loaded.placements]
        material = union_all(parts)
        assert box(0, 0, w, h).covers(material)
        assert material.area == pytest.approx(shape.area * len(parts))
        assert loaded.fill_percent == pytest.approx(100 * material.area / (w*h))
        assert loaded.max_overhang_mm == 0


def test_strip_timeout_preserves_validated_grid():
    shape = import_dxf(Path(__file__).parent / "fixtures/l_shape.dxf").candidates[0].geometry

    def stop_after_pairs(percent, message):
        if percent >= 86:
            control.start_timer(0)

    control = SearchControl(on_progress=stop_after_pairs)
    result = optimize_polygonal(geometry=shape, control=control, pallet_length_mm=1200,
                                pallet_width_mm=800, base_height_mm=10, max_total_height_mm=500,
                                bundle_height_mm=20, boxes_per_bundle=5)
    assert control.stop_reason
    assert result[0].total_bundles == 120


@pytest.mark.parametrize("shape,w,h", [
    (box(0, 2, 3, 3).union(box(1, 0, 2, 2)), 4, 4),
    (Polygon([(0, 0), (2, 0), (2, 1), (3, 1), (3, 2), (1, 2), (1, 1), (0, 1)]), 5, 2),
    (Polygon([(0, 0), (5, 0), (4, 1), (1, 2), (0, 4)]), 5, 4),
], ids=["T-contact", "zigzag", "slanted"])
def test_arbitrary_contacts(shape, w, h):
    best, baseline = solve(shape, w, h)
    assert best.total_bundles == 2 and baseline.total_bundles == 1
    a, b = [place_dxf_profile(shape, p, *best.display_offset()) for p in best.placements]
    assert a.intersection(b).area == 0
    assert box(0, 0, w, h).covers(a.union(b))


def test_decimal_origin_and_reversed_profile():
    from shapely import affinity
    shape = Polygon([(0, 0), (60, 0), (60, 78.00000000000001), (30, 78), (30, 20), (0, 20)])
    for angle in (0, 90, 180, 270):
        a = affinity.translate(affinity.rotate(shape, angle), 13.33125, 11.69375)
        assert solve(a, 90, 78)[0].total_bundles == 2
        assert solve(a, 60, 98)[0].total_bundles == 2
        assert solve(a, 60, 97.99)[0].total_bundles == 1


def test_compact_pair_when_rectangular_pair_fits():
    shape = Polygon([(0, 0), (60, 0), (60, 78), (30, 78), (30, 20), (0, 20)])
    best, baseline = solve(shape, 60, 156)
    assert best.total_bundles == baseline.total_bundles == 2
    assert max(p.top for p in best.placements) == 98


def test_nfp_finds_pair_without_vertex_sampler(monkeypatch):
    monkeypatch.setattr("optimization.polygonal._blocks", lambda *args: ())
    shape = box(0, 2, 3, 3).union(box(1, 0, 2, 2))
    best = solve(shape, 4, 4)[0]
    assert best.total_bundles == 2
    assert best.name != "С дозаполнением"


@pytest.mark.parametrize("blocks", [True, False], ids=["P-blocks", "T-lines"])
def test_eight_interlocking_pieces(tmp_path, blocks):
    import ezdxf
    from shapely import affinity

    if blocks:
        height = 133 + 181/240
        shape = Polygon([(0, 0), (0, 111), (54, 111), (54, 39),
                         (111, 39), (111, height), (154, height), (154, 0)])
        pitch, row, shift, w = 197, 150, 43, 394
    else:
        height = 111
        shape = Polygon([(0, 72), (0, 111), (141, 111), (141, 72),
                         (111, 72), (111, 0), (57, 0), (57, 72)])
        pitch, row, shift, w = 195, 111, 84, 420
    doc = ezdxf.new()
    doc.units = 4
    expected = []
    for y in (0, row):
        for x in (0, pitch):
            for angle, dx, dy in [(0, shift, 0), (180, 0, row-height)]:
                piece = affinity.translate(affinity.rotate(shape, angle), x+dx, y+dy)
                expected.append(piece)
                target = doc.modelspace()
                if blocks:
                    name = f"piece{len(expected)}"
                    target.add_blockref(name, (0, 0))
                    target = doc.blocks.new(name)
                coords = list(piece.exterior.coords)
                for start, end in zip(coords, coords[1:]):
                    target.add_line(start, end)
    path = tmp_path / "layout.dxf"
    doc.saveas(path)
    imported = import_dxf(path)
    source = imported.candidates[imported.preferred_index].geometry
    assert source.area == pytest.approx(shape.area)
    best = solve(source, w, row*2)[0]
    assert best.total_bundles == 8
    for p in best.placements:
        actual = place_dxf_profile(source, p, *best.display_offset())
        match = min(expected, key=actual.hausdorff_distance)
        assert actual.hausdorff_distance(match) < 1e-7
        expected.remove(match)


def test_compact_four_when_rectangular_grid_fits():
    shape = Polygon([(0, 0), (60, 0), (60, 78), (30, 78), (30, 20), (0, 20)])
    best, baseline = solve(shape, 120, 156)
    assert best.total_bundles == baseline.total_bundles == 4
    assert best.footprint_area == 120 * 98 < baseline.footprint_area


@pytest.mark.parametrize("vertical", [False, True])
def test_t_groups_close_central_space_with_separate_insets(vertical):
    shape = box(0, 250, 350, 350).union(box(100, 0, 250, 250))
    w, h = (800, 1200) if vertical else (1200, 800)
    best = optimize_polygonal(
        geometry=shape, mirror_enabled=False, pallet_length_mm=w+20, pallet_width_mm=h+40,
        max_overhang_mm=-10, width_overhang_mm=-20, base_height_mm=10,
        max_total_height_mm=110, bundle_height_mm=100, boxes_per_bundle=5)[0]
    assert best.total_bundles == 8
    assert best.footprint_area <= 1200 * 600
    assert not any(p.flipped for p in best.placements)
    parts = [place_dxf_profile(shape, p, *best.display_offset()) for p in best.placements]
    material = union_all(parts)
    assert box(10, 20, w+10, h+20).covers(material)
    assert material.area == pytest.approx(8 * shape.area)
    assert material.envelope.centroid.equals(box(0, 0, w+20, h+40).centroid)


def test_close_explicit_gap_between_two_groups_of_four():
    from optimization.polygonal import _close_groups
    from optimization.rectangular import RectPlacement

    shape = box(0, 200, 300, 300).union(box(100, 0, 200, 200))
    # Two 2 x 2 groups at opposite edges of a 1400 mm pallet.
    items = [RectPlacement(x, y, 300, 300, False)
             for x in (0, 300, 800, 1100) for y in (0, 300)]
    joined = next(_close_groups(items, shape, SearchControl()))
    assert [p.x_mm for p in joined] == [0, 0, 300, 300, 600, 600, 900, 900]
    parts = [place_dxf_profile(shape, p, 0, 0) for p in joined]
    assert union_all(parts).area == pytest.approx(8 * shape.area)
