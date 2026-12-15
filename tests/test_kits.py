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
    p = order(linked(100, 2, unit=2), linked(200, 1, unit=1), linked(100, 1, 2), linked(100, 1, 2),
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
    p = order(linked(100, 1, unit=1), linked(100, 1, unit=1))
    pallets, rest = repeat_layer(p, [Piece(0, 0)], control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1
    assert [pos.item for pos in pallets[0]] == [0, 1]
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


@pytest.mark.parametrize("manual", [False, True])
def test_max_rolls_over_at_height_with_unequal_quantities(manual):
    p = order(linked(100, 8), linked(100, 7), length=200, height=300)
    if manual:
        pallets, rest = repeat_layer(p, [Piece(0, 0), Piece(100, 0, item=1)], control=SearchControl())
    else:
        pallets, rest = pack(p, control=SearchControl())
    assert rest == [1, 0]
    assert [Counter(pos.item for pos in pallet) for pallet in pallets] == [
        {0: 3, 1: 3}, {0: 3, 1: 3}, {0: 1, 1: 1}]
    assert max(pos.z for pallet in pallets for pos in pallet) == 200


def test_max_leaves_unpaired_bundles_even_with_space():
    p = order(linked(100, 6), linked(100, 1), length=300, height=200)
    pallets, rest = pack(p, control=SearchControl())
    assert rest == [5, 0]
    assert len(pallets) == 1
    assert Counter(pos.item for pos in pallets[0]) == {0: 1, 1: 1}


def test_missing_dxf_uses_free_deck_then_next_pallet(tmp_path):
    p = order(linked(100, 2, 0), linked(100, 5, 0), length=200, height=200)
    b = p.order[1].bundle
    b.mode = "dxf_bounds"
    b.dxf_source = str(save_dxf(tmp_path, lambda m: m.add_lwpolyline(
        [(0, 0), (100, 0), (100, 100), (0, 100)], close=True)))
    pallets, rest = repeat_layer(p, [Piece(100, 0, True)], control=SearchControl())
    assert rest == [0, 0] and [len(pallet) for pallet in pallets] == [4, 3]
    assert all(pos.x == (100 if pos.item == 0 else 0) for pos in pallets[0])
    assert all(pos.item == 1 for pos in pallets[1])
    scene = mixed_scene(p, pallets[0], control=SearchControl())
    assert len(scene.batches) == 2 and scene.batches[1].mesh


def test_missing_type_auto_quantity_on_partial_manual_pallet():
    p = order(linked(100, 1), linked(100, 1), length=200, height=300)
    p.auto_quantity = True
    pallets, _ = repeat_layer(p, [Piece(0, 0)], control=SearchControl())
    assert len(pallets) == 1
    assert Counter(pos.item for pos in pallets[0]) == {0: 3, 1: 3}


def test_max_keeps_room_for_missing_member_on_top():
    p = order(linked(100, 7), linked(100, 1), length=100, height=400)
    pallets, rest = repeat_layer(p, [Piece(0, 0)], control=SearchControl())
    assert rest == [6, 0]
    assert len(pallets) == 1 and len(pallets[0]) == 2
    assert pallets[0][-1].item == 1 and pallets[0][-1].z == 100


def test_max_auto_odd_capacity_and_loose_filler():
    p = order(linked(100, 1), linked(100, 1), linked(100, 1, 0), length=500)
    p.auto_quantity = True
    pallets, _ = pack(p, control=SearchControl())
    assert Counter(t.item for t in pallets[0]) == {0: 2, 1: 2, 2: 1}


def test_max_three_members_unequal_stock():
    p = order(linked(100, 7), linked(100, 6), linked(100, 3), length=500)
    pallets, rest = pack(p, control=SearchControl())
    assert rest == [4, 3, 0]
    assert len(pallets) == 3
    assert all(Counter(t.item for t in pallet) == {0: 1, 1: 1, 2: 1} for pallet in pallets)


def test_partial_edge_deck_for_loose_bundles():
    rows = [item(480, 320, 100, 20), item(610, 480, 100, 40),
            item(402.9998, 548.9994, 100, 30), item(266, 503.9997, 100, 30)]
    rows[2].kit = rows[3].kit = 1
    project = Project(pallet=PalletSettings(1200, 800, 144, 1344), order=rows)
    pallets, remaining = pack(project, control=SearchControl())
    assert len(pallets) == 4 and not any(remaining)
    for pallet in pallets:
        counts = Counter(p.item for p in pallet)
        assert counts[2] == counts[3]
    second = pallets[1]
    assert Counter(p.item for p in second) == {1: 18, 2: 6, 3: 6}
    for z in range(444, 1344, 100):
        level = sorted((p for p in second if p.z == z), key=lambda p: p.x)
        assert len(level) == 2 and all(p.rotated for p in level)
        assert [p.x for p in level] == pytest.approx([99, 579], abs=0.001)
        assert all(p.y == pytest.approx(95) for p in level)


def test_partial_join_does_not_span_a_gap():
    from optimization.mixed import _aligned_surfaces
    tops = [(0, 0, 110, 40), (0, 40, 100, 26), (0, 67, 110, 10)]
    result = _aligned_surfaces(tops, False, SearchControl())
    assert (0, 0, 100, 66) in result
    assert sum(a*b for _, _, a, b in result) == 8100
    assert all(y+b <= 66 or y >= 67 for _, y, a, b in result)


def test_material_shift_moves_whole_stack_and_preserves_kit(tmp_path):
    from optimization.mixed import Placement
    from optimization.mixed_support import MaterialSupport

    path = save_dxf(tmp_path, lambda m: m.add_lwpolyline(
        [(0, 0), (200, 0), (200, 100), (75, 100), (75, 50), (0, 50)], close=True))
    base = linked(200, 1)
    base.bundle.mode = "dxf_bounds"
    base.bundle.dxf_source = str(path)
    project = order(base, item(100, 100, 100, 2), length=200, height=300)
    audit = MaterialSupport(project, SearchControl())
    original = [Placement(0, 0, 0, 0, False), Placement(1, 50, 0, 100, False),
                Placement(1, 50, 0, 200, False)]
    assert audit.minimum(original) == pytest.approx((0.875, 100))
    result = audit.improve(original)
    assert result[0] == original[0]
    assert result[1].x == result[2].x == 75
    assert audit.minimum(result)[0] == pytest.approx(1)
    # With one loose bundle the automatic layout also has room to slide.
    project.order[1].quantity = 1
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1
    assert audit.minimum(pallets[0])[0] == pytest.approx(1)


def test_material_support_excludes_holes_and_joins_different_heights(tmp_path):
    from optimization.mixed import Placement
    from optimization.mixed_support import MaterialSupport

    def draw(m):
        for a, b in [(0, 100), (25, 75)]:
            m.add_lwpolyline([(a, a), (b, a), (b, b), (a, b)], close=True)

    base = item(100, 100, 100, 1)
    base.bundle.mode = "dxf_bounds"
    base.bundle.dxf_source = str(save_dxf(tmp_path, draw))
    project = order(base, item(100, 100, 50, 2), item(200, 100, 100, 1), height=200)
    audit = MaterialSupport(project, SearchControl())
    pallet = [Placement(0, 0, 0, 0, False), Placement(1, 100, 0, 0, False),
              Placement(1, 100, 0, 50, False), Placement(2, 0, 0, 100, False)]
    assert audit.minimum(pallet) == pytest.approx((0.875, 100))
    assert audit.minimum([pallet[0]]) is None
