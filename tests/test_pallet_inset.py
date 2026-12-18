import pytest
from shapely import box

from models.manual_layer import ManualLayer, ManualPlacement
from models.mixed_manual import MixedLayer
from models.project import BundleSettings, OrderItem, PalletSettings, Project
from optimization.mixed import pack
from optimization.polygonal import optimize_polygonal
from optimization.rectangular import optimize_rectangular
from optimization.search_control import SearchControl


@pytest.mark.parametrize("contour", [False, True])
def test_signed_inset_reduces_capacity(contour):
    options = dict(pallet_length_mm=1200, pallet_width_mm=800, base_height_mm=144,
                   max_total_height_mm=244, bundle_height_mm=100, boxes_per_bundle=1)
    if contour:
        options["geometry"] = box(0, 0, 400, 400)
        solve = optimize_polygonal
    else:
        options.update(bundle_length_mm=400, bundle_width_mm=400)
        solve = optimize_rectangular
    assert solve(**options)[0].bundles_per_layer == 6
    best = solve(**options, max_overhang_mm=-20)[0]
    assert best.bundles_per_layer == 2
    assert best.max_overhang_mm == 0
    dx, dy = best.display_offset()
    for pos in best.placements:
        assert 20 <= pos.x_mm + dx <= 780
        assert 20 <= pos.y_mm + dy <= 380
    with pytest.raises(ValueError, match="Отступ"):
        solve(**options, max_overhang_mm=-400)


def test_inset_at_exact_boundary_and_manual_violation():
    deck = PalletSettings(241, 141, 10, 110, -20.5)
    bundle = BundleSettings("rectangular", 100, 100, 100, 1)
    project = Project(pallet=deck, order=[OrderItem("A", 3, bundle)])
    loads, rest = pack(project, control=SearchControl())
    assert rest == [0] and len(loads) == 2
    for positions in loads:
        assert all(20.5 <= p.x <= 120.5 and p.y == 20.5 for p in positions)
    mixed = MixedLayer(project, loads[0])
    single = ManualLayer(box(0, 0, 100, 100), deck, bundle, [ManualPlacement(20.5, 20.5)])
    for layer in (mixed, single):
        assert not layer.validate().errors
        layer.placements[0] = type(layer.placements[0])(20.49, 20.5)
        assert "отступ" in layer.warnings()
    deck.max_overhang_mm = -80
    with pytest.raises(ValueError, match="Отступ"):
        pack(project, control=SearchControl())
