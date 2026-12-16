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
