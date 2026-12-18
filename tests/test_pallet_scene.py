import numpy as np
import pytest
from shapely.geometry import Polygon

from optimization.rectangular import optimize_rectangular
from optimization.search_control import SearchControl, SearchStopped
from visualization.pallet_scene import prepare_pallet_scene


@pytest.fixture(scope="module")
def large_layout():
    return optimize_rectangular(pallet_length_mm=1200, pallet_width_mm=800, base_height_mm=144,
                                max_total_height_mm=1800, bundle_length_mm=40, bundle_width_mm=30,
                                bundle_height_mm=100, boxes_per_bundle=10)[0]


@pytest.mark.parametrize("use_dxf", [False, True])
def test_scene_contains_every_bundle_including_last_layer(use_dxf, large_layout):
    variant = large_layout
    geometry = Polygon([(0, 0), (40, 0), (40, 30), (0, 30)],
                       holes=[[(5, 5), (10, 5), (10, 12), (5, 12)]]) if use_dxf else None
    scene = prepare_pallet_scene(variant, geometry=geometry, control=SearchControl())
    assert scene.bundle_count == variant.total_bundles == 12800
    origins = np.concatenate([batch.origins for batch in scene.batches])
    levels, counts = np.unique(origins[:, 2], return_counts=True)
    assert levels.tolist() == [144 + 100 * i for i in range(variant.layers)]
    assert np.all(counts == variant.bundles_per_layer)
    if use_dxf:
        assert len(scene.batches) <= 4
        assert all(batch.mesh[2] for batch in scene.batches)
    else:
        assert len(scene.batches) <= 2


def test_scene_preparation_cancels_without_returning_incomplete_geometry(large_layout):
    variant = large_layout
    seen = []

    def cancel_during_positions(percent, message):
        seen.append(percent)
        if percent >= 25:
            control.cancel()

    control = SearchControl(on_progress=cancel_during_positions)
    with pytest.raises(SearchStopped):
        prepare_pallet_scene(variant, control=control)
    assert seen == sorted(seen)
    assert 25 <= seen[-1] < 100


def test_3d_fills_are_lighter_and_remain_distinct():
    from visualization.pallet_scene import mixed_color
    from visualization.viewport import _bundle_fill

    colors = ["#d5dce3"] + [mixed_color(i) for i in range(12)]
    fills = [_bundle_fill(color) for color in colors]
    assert len(set(fills)) == len(colors)
    for color, fill in zip(colors, fills):
        original = bytes.fromhex(color[1:])
        pastel = bytes.fromhex(fill[1:])
        assert all(a < b < 255 for a, b in zip(original, pastel))
        assert 0 < max(pastel) - min(pastel) < max(original) - min(original)
