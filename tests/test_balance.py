from collections import Counter

import pytest

from models.project import PalletSettings, Project
from optimization.balance import Balance
from optimization.mixed import Placement, pack
from optimization.mixed_support import MaterialSupport
from optimization.search_control import SearchControl
from tests.test_mixed import item
from tests.test_mixed_contours import profile


def test_exchange_between_equal_footprints_reduces_peak_and_spread():
    project = Project(pallet=PalletSettings(300, 100, 0, 1800),
                      order=[item(100, 100, h, n) for h, n in [(350, 1), (250, 2), (150, 4)]])
    control = SearchControl()
    pallets, rest = pack(project, control=control)
    assert len(pallets) == 1 and rest == [0, 0, 0]
    pallet = pallets[0]
    assert Counter(pos.item for pos in pallet) == {0: 1, 1: 2, 2: 4}
    assert Balance(project, control).metrics(pallet) == pytest.approx((0, 50))
    assert max(MaterialSupport(project, control).top(pos) for pos in pallet) == 500
    assert MaterialSupport(project, control).minimum(pallet)[0] == pytest.approx(1)


def test_offset_uses_material_of_rotated_asymmetric_dxf(tmp_path):
    row = profile(tmp_path/'shape', [(0, 0), (100, 0), (100, 25), (25, 25), (25, 100), (0, 100)])
    project = Project(order=[row])
    control = SearchControl()
    balance = Balance(project, control)
    pallet = balance.improve([Placement(0, 0, 0, 144, True, True, True)])
    shape = MaterialSupport(project, control).shape(pallet[0])
    assert (shape.centroid.x, shape.centroid.y) == pytest.approx((600, 400))
    assert balance.metrics(pallet) == pytest.approx((0, 0))


def test_keep_bridges_and_do_not_raise_overhanging_stacks():
    project = Project(pallet=PalletSettings(300, 100, 0, 500, 20),
                      order=[item(100, 100, 100, 5), item(200, 100, 100, 1)])
    balance = Balance(project, SearchControl())
    bridge = [Placement(0, 0, 0, 0, False), Placement(0, 100, 0, 0, False),
              Placement(1, 0, 0, 100, False)]
    assert balance.metrics(bridge)[1] is None
    assert balance.improve(bridge) == bridge
    pallet = [Placement(0, x, 0, z, False) for x, z in
              [(-20, 0), (80, 0), (180, 0), (180, 100), (180, 200)]]
    result = balance.improve(pallet)
    assert Counter(pos.x for pos in result)[min(pos.x for pos in result)] == 1
    assert all(0 <= pos.x <= 200 for pos in result)


def test_incomplete_upper_layer_moves_closer_to_centre():
    project = Project(order=[item(400, 300, 200, 9)])
    control = SearchControl()
    pallets, _ = pack(project, control=control)
    assert Balance(project, control).metrics(pallets[0])[0] < 30
    assert MaterialSupport(project, control).minimum(pallets[0])[0] == pytest.approx(1)


def test_multi_bundle_exchange_when_single_transfer_cannot_help():
    project = Project(pallet=PalletSettings(200, 100, 0, 900),
                      order=[item(100, 100, h, n) for h, n in [(200, 4), (500, 1), (300, 1)]])
    pallet = [Placement(i, x, 0, z, False) for x, last in [(0, 1), (100, 2)]
              for i, z in [(0, 0), (0, 200), (last, 400)]]
    control = SearchControl()
    balance = Balance(project, control)
    assert balance.metrics(pallet)[1] == 200
    improved = balance.improve(pallet)
    assert Counter(p.item for p in improved) == Counter(p.item for p in pallet)
    assert balance.metrics(improved) == pytest.approx((0, 0))
    assert max(MaterialSupport(project, control).top(p) for p in improved) == 800
    assert MaterialSupport(project, control).minimum(improved)[0] == pytest.approx(1)


def test_vertical_columns_use_empty_deck_and_balance_partial_layer():
    project = Project(pallet=PalletSettings(400, 100, 144, 1344),
                      order=[item(100, 100, 100, 10)])
    project.optimization.layer_mode = "vertical"
    control = SearchControl()
    pallets, rest = pack(project, control=control)
    assert rest == [0] and len(pallets) == 1
    assert Counter(pos.x for pos in pallets[0]) == {0: 2, 100: 3, 200: 3, 300: 2}
    assert Balance(project, control).metrics(pallets[0]) == pytest.approx((0, 100))
    assert MaterialSupport(project, control).minimum(pallets[0])[0] == pytest.approx(1)


def test_vertical_balancing_preserves_kit_ids_and_orientations():
    from optimization.bonding import vertical

    project = Project(pallet=PalletSettings(400, 100, 0, 800),
                      order=[item(100, 100, 100, 4), item(100, 100, 100, 4)])
    project.optimization.layer_mode = "vertical"
    for row in project.order:
        row.kit = 1
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1
    assert Counter(p.item for p in pallets[0]) == {0: 4, 1: 4}
    assert vertical(project, pallets[0])
    assert max(p.z for p in pallets[0]) == 100


def test_mixed_rectangular_order_closes_gaps_and_centres_rows():
    from models.mixed_manual import MixedLayer
    from shapely import union_all

    project = Project(order=[item(420, 286, 200, 360), item(360, 252, 200, 400)])
    for row in project.order:
        row.bundle.single_box_height_mm = 10
        row.bundle.boxes_per_bundle = 20
        row.set_boxes(row.quantity * 20)
    control = SearchControl()
    pallets, rest = pack(project, control=control)
    assert rest == [0, 0] and len(pallets) == 12
    assert Counter(pos.item for pallet in pallets for pos in pallet) == {0: 360, 1: 400}
    assert Counter(pos.item for pos in pallets[7]) == {0: 32, 1: 32}
    balance = Balance(project, control)
    audit = MaterialSupport(project, control)
    for pallet in pallets:
        assert balance.metrics(pallet)[0] < 3
        assert audit.minimum(pallet)[0] == pytest.approx(1)
        assert not MixedLayer(project, pallet).warnings()
        for z in {p.z for p in pallet}:
            layer = union_all([audit.shape(p) for p in pallet if p.z == z])
            assert layer.geom_type == "Polygon" and not layer.interiors


@pytest.mark.parametrize("deck", [PalletSettings(), PalletSettings(840, 1220, 144, 1800, -20, -10)])
def test_mixed_partial_order_centres_bridged_levels_inside_insets(deck):
    from models.mixed_manual import MixedLayer

    project = Project(pallet=deck, order=[item(420, 286, 200, 24), item(360, 252, 200, 32)])
    control = SearchControl()
    pallets, rest = pack(project, control=control)
    assert rest == [0, 0] and len(pallets) == 1
    load = pallets[0]
    assert Counter(p.item for p in load) == {0: 24, 1: 32}
    assert sorted(Counter(p.z for p in load).values()) == [8] * 7
    assert Balance(project, control).metrics(load)[0] < 1
    assert MaterialSupport(project, control).minimum(load)[0] == pytest.approx(1)
    assert not MixedLayer(project, load).warnings()


def test_compact_upper_rows_of_971_box_order():
    from models.mixed_manual import MixedLayer
    from reports.data import mixed_pallets

    rows = [item(x, y, 10, 1) for x, y in [(381, 300), (381, 300), (160, 200)]]
    for row in rows:
        row.bundle.boxes_per_bundle = 20
        row.set_boxes(971)
    project = Project(order=rows)
    project.optimization.alternate_layers = True
    control = SearchControl()
    pallets, rest = pack(project, control=control)
    assert rest == [0, 0, 0]
    assert [s.boxes for s in mixed_pallets(project, pallets)] == [1271, 1642]
    deck = pallets[1]
    assert len(deck) == 83
    assert not MixedLayer(project, deck).validate().errors
    assert Balance(project, control).metrics(deck)[0] < 22
    assert {(p.x, p.y) for p in deck if p.z == 1144 and p.x < 300} == {
        (100, 80), (100, 240), (100, 400), (100, 560)}
    assert MaterialSupport(project, control).minimum(deck)[0] == pytest.approx(1)


@pytest.mark.parametrize("gap", ["void", "short", "balanced"])
def test_layer_compaction_rejects_bad_support_or_worse_balance(gap):
    project = Project(pallet=PalletSettings(300 if gap == "balanced" else 500, 100, 0, 300),
                      order=[item(100, 100, 100, 5), item(100, 100, 100, 2)])
    deck = [Placement(0, x, 0, 0, False) for x in (0, 200)]
    if gap != "void":
        project.order[0].bundle.single_box_height_mm = 10
        project.order[0].bundle.boxes_per_bundle = 10
        deck.append(Placement(0, 100, 0, 0, False, short_boxes=5 if gap == "short" else 0))
    deck += [Placement(1, x, 0, 100, False) for x in (0, 200)]
    assert Balance(project, SearchControl()).compact_layers(deck) == deck
