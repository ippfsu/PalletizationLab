import pytest
from shapely import box

from models.project import PalletSettings, Project
from optimization.bonding import contact, vertical
from optimization.mixed import pack
from optimization.mixed_support import MaterialSupport
from optimization.search_control import SearchControl
from storage.results import inputs
from tests.test_mixed import item
from tests.test_rectangular_optimizer import run


def test_support_distribution_and_holes():
    control = SearchControl()
    upper = [box(0, 0, 100, 100)]
    def split(x):
        return contact([box(0, 0, x, 100), box(x, 0, 100, 100)], upper, control)
    assert split(50) == pytest.approx((100, .5))
    assert split(50)[1] > split(75)[1] > split(98)[1] > contact(upper, upper, control)[1]
    frame = upper[0].difference(box(20, 20, 80, 80))
    assert contact([frame], upper, control) == pytest.approx((64, 0))


def test_half_turn_respects_user_minimum():
    for mode in ("auto", "bond"):
        v = run(layer_mode=mode, pallet_length_mm=400, pallet_width_mm=500,
                bundle_length_mm=300, bundle_width_mm=200, minimum_support_percent=95)[0]
        assert v.bundles_per_layer == 3 and not v.alternating_used
        assert v.minimum_support_percent == 100


def test_bonding_capacity_loss_requires_opt_in():
    opts = dict(pallet_length_mm=600, pallet_width_mm=700,
                bundle_length_mm=300, bundle_width_mm=200, layer_mode="bond")
    full = run(**opts)[0]
    bonded = run(**opts, allow_capacity_loss=True)[0]
    assert full.bundles_per_layer == 7 and not full.alternating_used
    assert bonded.bundles_per_layer == 6 and bonded.alternating_used
    assert bonded.minimum_support_percent == 100


def test_vertical_keeps_identical_layers_without_repeat_limit():
    variants = run(layer_mode="vertical", allow_capacity_loss=True, max_total_height_mm=10144)
    for v in variants:
        assert len(v.layer_placements) == 50 and not v.alternating_used
        assert all(layer == v.placements for layer in v.layer_placements)


@pytest.mark.parametrize("kit", [False, True])
def test_vertical_keeps_product_and_orientation_even_with_same_base(kit):
    p = Project(pallet=PalletSettings(200, 100, 10, 310),
                order=[item(100, 100, 200, 1), item(100, 100, 100, 4)])
    if kit:
        for row in p.order:
            row.kit = 1
        p.order[0].quantity = 2
        p.order[1].per_kit = 2
    p.optimization.layer_mode = "vertical"
    pallets, rest = pack(p, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 2
    assert all(vertical(p, pallet) for pallet in pallets)


@pytest.mark.parametrize("loss,count", [(False, 21), (True, 18)])
def test_mixed_auto_bonding(loss, count):
    p = Project(pallet=PalletSettings(600, 700, 10, 310),
                order=[item(300, 200, 100, 21)], auto_quantity=True)
    p.optimization.layer_mode = "bond"
    p.optimization.allow_capacity_loss = loss
    pallets, _ = pack(p, control=SearchControl())
    assert len(pallets) == 1 and len(pallets[0]) == count
    assert MaterialSupport(p, SearchControl()).minimum(pallets[0])[0] == pytest.approx(1)


def test_legacy_and_new_modes():
    p = Project.from_dict({"optimization": {"alternate_layers": False}})
    assert p.optimization.layer_mode == "auto" and not p.optimization.allow_capacity_loss
    keys = [inputs(p, mixed) for mixed in (False, True)]
    p.optimization.layer_mode = "bond"
    p.optimization.allow_capacity_loss = True
    assert Project.from_dict(p.to_dict()).optimization == p.optimization
    assert all(inputs(p, mixed) != keys[mixed] for mixed in (False, True))


def test_polygonal_stack_quarter_turn_and_vertical_override():
    from optimization.polygonal_stack import optimize_polygonal_stack

    options = dict(geometry=box(0, 0, 20, 10), pallet_length_mm=40, pallet_width_mm=40,
                   base_height_mm=10, max_total_height_mm=40, bundle_height_mm=10,
                   boxes_per_bundle=1)
    bond = optimize_polygonal_stack(**options, layer_mode="bond", alternate_layers=False)[0]
    straight = optimize_polygonal_stack(**options, layer_mode="vertical")[0]
    assert bond.total_bundles == straight.total_bundles == 24
    assert bond.alternating_used and bond.minimum_support_percent == 100
    assert not straight.alternating_used
    a, b, c = bond.layer_placements
    assert a is c and a[0].rotated != b[0].rotated


def test_order_not_dropped_when_smaller_footprint_fails():
    p = Project(pallet=PalletSettings(600, 700, 10, 310),
                order=[item(300, 200, 100, 18), item(700, 100, 100, 1)])
    p.optimization.layer_mode = "bond"
    p.optimization.allow_capacity_loss = True
    pallets, rest = pack(p, control=SearchControl())
    assert rest == [0, 0] and sum(map(len, pallets)) == 19


def test_disabling_alternation_still_allows_different_products_above_each_other():
    p = Project(pallet=PalletSettings(200, 100, 10, 310),
                order=[item(100, 100, 200, 1), item(100, 100, 100, 4)])
    p.optimization.alternate_layers = False
    pallets, rest = pack(p, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1 and not vertical(p, pallets[0])
    p.optimization.layer_mode = "vertical"
    pallets, rest = pack(p, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 2 and all(vertical(p, load) for load in pallets)
