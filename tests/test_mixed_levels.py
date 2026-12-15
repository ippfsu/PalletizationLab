from collections import Counter

import pytest

from models.mixed_manual import MixedLayer
from models.project import PalletSettings, Project
from optimization.mixed import pack
from optimization.mixed_contours import _Search
from optimization.mixed_support import MaterialSupport
from optimization.search_control import SearchControl
from tests.test_dxf_importer import save_dxf
from tests.test_mixed import item
from tests.test_mixed_contours import profile


@pytest.mark.parametrize("auto", [False, True])
def test_two_interlocked_bases_support_a_rotated_bridge(tmp_path, auto):
    base = profile(tmp_path/'base', [(0, 0), (120, 0), (120, 40), (40, 40), (40, 100), (0, 100)])
    insert = item(80, 60, 100, 1)
    bridge = item(100, 120, 60, 1)
    for row in (base, insert, bridge):
        row.kit = 1
    project = Project(pallet=PalletSettings(120, 100, 10, 170),
                      order=[base, insert, bridge], auto_quantity=auto)
    search = _Search(project, SearchControl())
    assert not search.run(0, False, search.fill)[0]
    pallets, rest = pack(project, control=SearchControl())
    assert len(pallets) == 1
    if not auto:
        assert rest == [0, 0, 0]
    pallet = pallets[0]
    assert Counter(p.item for p in pallet) == {0: 1, 1: 1, 2: 1}
    top = next(p for p in pallet if p.item == 2)
    assert top.rotated and top.z == 110
    assert MaterialSupport(project, SearchControl()).minimum(pallet) == pytest.approx((1, 110))
    layer = MixedLayer(project, pallet)
    for z in layer.groups:
        layer.z = z
        assert not layer.warnings()


def test_asymmetric_hole_controls_upper_orientation_and_threshold(tmp_path):
    def draw(m):
        for x, y, w, h in [(0, 0, 100, 60), (10, 10, 30, 40)]:
            m.add_lwpolyline([(x, y), (x+w, y), (x+w, y+h), (x, y+h)], close=True)
    ring = item(100, 60, 100, 2)
    ring.bundle.mode = "polygonal_stack"
    ring.bundle.dxf_source = str(save_dxf(tmp_path, draw))
    project = Project(pallet=PalletSettings(100, 60, 0, 200),
                      order=[ring, item(100, 60, 100, 1)])
    search = _Search(project, SearchControl())
    placed = [search.place_level(0, [], 1)]
    assert placed[0].pose.half_turned
    assert search.place_level(1, placed, 0) is None
    upper = search.place_level(0, placed, 0)
    assert upper.pose.half_turned and upper.pose.z == 100
    project.optimization.minimum_support_percent = 80
    assert search.place_level(1, placed, 0).pose.z == 100
    project.optimization.minimum_support_percent = 80.01
    assert search.place_level(1, placed, 0) is None


def test_tall_neighbour_still_blocks_upper_layer():
    project = Project(pallet=PalletSettings(100, 60, 0, 200),
                      order=[item(60, 60, 100, 1), item(40, 60, 150, 1), item(100, 60, 100, 1)])
    project.optimization.minimum_support_percent = 55
    search = _Search(project, SearchControl())
    placed = [search.place_level(0, [], 0)]
    placed.append(search.place_level(1, placed, 0))
    assert search.place_level(2, placed, 0) is None
    assert search.place_level(2, placed[:1], 0).pose.z == 100
