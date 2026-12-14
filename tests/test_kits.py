from collections import Counter

import pytest

from models.kits import incomplete, requirements
from models.mixed_manual import Piece
from models.project import PalletSettings, Project
from optimization.mixed import pack, repeat_layer
from optimization.search_control import SearchControl, SearchStopped
from storage.project_manager import load_project, save_project
from tests.test_dxf_importer import save_dxf
from tests.test_mixed import item
from visualization.pallet_scene import mixed_scene


def linked(x, count, kit=1, unit=0):
    row = item(x, 100, 100, count)
    row.kit = kit
    row.per_kit = unit
    return row


def order(*rows, length=300, height=100):
    return Project(pallet=PalletSettings(length, 100, 0, height), order=list(rows))


def test_keep_whole_order_together_before_loose_boxes():
    p = order(linked(100, 1), linked(200, 1), item(200, 100, 100, 1))
    pallets, rest = pack(p, control=SearchControl())
    assert rest == [0, 0, 0]
    assert [sorted(pos.item for pos in pallet) for pallet in pallets] == [[0, 1], [2]]


def test_reject_incomplete_order_and_pack_other_groups():
    p = order(linked(100, 2), linked(200, 1), linked(100, 1, 2), linked(100, 1, 2),
              item(100, 100, 100, 1))
    pallets, rest = pack(p, control=SearchControl())
    assert rest == [2, 1, 0, 0, 0]
    assert len(pallets) == 1 and sorted(pos.item for pos in pallets[0]) == [2, 3, 4]


def test_volume_alone_does_not_guarantee_fit():
    p = order(linked(160, 1), linked(160, 1), length=230)
    p.pallet.width_mm = 140
    assert pack(p, control=SearchControl()) == ([], [1, 1])


@pytest.mark.parametrize("manual", [True, False])
@pytest.mark.parametrize("auto", [True, False])
def test_repeat_two_to_one_without_orphans(manual, auto):
    p = order(linked(100, 7, unit=2), linked(100, 4, unit=1), height=200)
    p.auto_quantity = auto
    template = [Piece(0, 0), Piece(100, 0), Piece(200, 0, item=1)]
    if manual:
        pallets, rest = repeat_layer(p, template, control=SearchControl())
    else:
        pallets, rest = pack(p, control=SearchControl())
    assert [len(pallet) for pallet in pallets] == ([6] if auto else [6, 3])
    for pallet in pallets:
        counts = Counter(pos.item for pos in pallet)
        assert counts[0] == 2*counts[1]
    if not auto:
        assert rest == [1, 1]


def test_manual_missing_member_and_explicit_warning():
    p = order(linked(100, 1), linked(100, 1))
    assert repeat_layer(p, [Piece(0, 0)], control=SearchControl()) == ([], [1, 1])
    assert list(incomplete(requirements(p), Counter({0: 1}))) == [1]


def test_linked_dxf_roundtrip_and_old_orders(tmp_path):
    p = order(linked(100, 1), linked(200, 1))
    old = p.to_dict()
    for i, row in enumerate(p.order):
        old["order"][i].pop("kit")
        old["order"][i].pop("per_kit")
        folder = tmp_path / str(i)
        folder.mkdir()
        x = row.bundle.box_length_mm
        path = save_dxf(folder, lambda m: m.add_lwpolyline(
            [(0, 0), (x, 0), (x, 100), (0, 100)], close=True))
        row.bundle.mode = "dxf_bounds"
        row.bundle.dxf_source = str(path)
        row.per_kit = 1
    assert not requirements(Project.from_dict(old))
    loaded, _ = load_project(save_project(p, tmp_path / "out"))
    assert requirements(loaded) == {1: {0: 1, 1: 1}}
    pallets, rest = pack(loaded, control=SearchControl())
    assert len(pallets) == 1 and rest == [0, 0]
    scene = mixed_scene(loaded, pallets[0], control=SearchControl())
    assert len(scene.batches) == 2 and all(b.mesh for b in scene.batches)


def test_cancel_kit_search():
    control = SearchControl()
    control.cancel()
    with pytest.raises(SearchStopped):
        pack(order(linked(100, 1), linked(200, 1)), control=control)
