import pytest
from shapely import box

from optimization.polygonal_stack import optimize_polygonal_stack, _support
from optimization.rectangular import RectPackingVariant, RectPlacement, _half_turn_layer
from optimization.search_control import SearchControl
from visualization.pallet_scene import prepare_pallet_scene


def stack(shape, total=74, threshold=95, alternate=True, width=10, limit=0):
    return optimize_polygonal_stack(
        geometry=shape, pallet_length_mm=width, pallet_width_mm=10,
        base_height_mm=14, max_total_height_mm=total, bundle_height_mm=20,
        boxes_per_bundle=5, alternate_layers=alternate, max_overhang_mm=limit,
        minimum_support_percent=threshold)[0]


def test_asymmetric_hole_and_cycle_roundtrip():
    shape = box(0, 0, 10, 10).difference(box(1, 1, 3, 3))
    v = stack(shape)
    assert v.layers == 3 and v.total_height_mm == 74
    assert v.total_boxes == 15 and v.alternating_used
    assert v.minimum_support_percent == pytest.approx(100*92/96)
    data = v.to_dict(compact=True)
    assert len(data["layer_cycle"]) == 2
    restored = RectPackingVariant.from_dict(data)
    a, b, next_a = restored.layer_placements
    assert a is next_a and b[0].half_turned != a[0].half_turned
    scene = prepare_pallet_scene(restored, geometry=shape, control=SearchControl())
    assert scene.bundle_count == 3 and len(scene.batches) == 2
    assert sorted(z for batch in scene.batches for z in batch.origins[:, 2]) == [14, 34, 54]
    for v in (stack(shape, threshold=96), stack(shape, alternate=False)):
        assert not v.alternating_used and v.minimum_support_percent == 100
        assert len(v.to_dict(compact=True)["layer_cycle"]) == 1


def test_overhang_and_height():
    shape = box(0, 0, 10, 10)
    v = stack(shape, total=73.99, width=8, limit=1)
    assert v.layers == 2 and v.total_height_mm == 54
    assert not v.alternating_used
    assert v.pallet_support_percent == 80 and v.minimum_support_percent == 100
    assert v.max_overhang_mm == 1 and v.overhang_area_mm2 == 20
    assert stack(shape, total=34).layers == 1
    with pytest.raises(ValueError):
        stack(shape, total=33.99)


def test_support_across_multiple_pieces_in_both_directions():
    a = [box(0, 0, 2, 1), box(2, 0, 4, 1)]
    b = [box(1, 0, 3, 1), box(3, 0, 5, 1)]
    assert _support(a, b, SearchControl()) == (50, False)
    c = [box(0, 0, 1, 2), box(1, 0, 2, 2)]
    d = [box(0, 0, 2, 1), box(0, 1, 2, 2)]
    assert _support(c, d, SearchControl()) == (100, False)


def test_flip_survives_whole_layer_rotation():
    items = [RectPlacement(0, 0, 3, 4, True, flipped=True)]
    assert _half_turn_layer(items)[0].flipped
    assert _half_turn_layer(_half_turn_layer(items)) == items
