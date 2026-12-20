from collections import Counter

import pytest
from shapely import union_all

from models.mixed_manual import MixedLayer
from models.project import PalletSettings, Project
from optimization.mixed import pack, repeat_layer
from optimization.mixed_support import MaterialSupport
from optimization.search_control import SearchControl
from tests.test_dxf_importer import save_dxf
from tests.test_mixed import item
from visualization.pallet_scene import mixed_scene


def profile(folder, points, count=1, height=100):
    folder.mkdir()
    path = save_dxf(folder, lambda m: m.add_lwpolyline(points, close=True))
    row = item(max(x for x, y in points), max(y for x, y in points), height, count)
    row.bundle.mode = "polygonal_stack"
    row.bundle.dxf_source = str(path)
    return row


def test_open_notch_and_rectangle_with_different_heights(tmp_path):
    base = profile(tmp_path/'base', [(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)], 2)
    small = item(60, 60, 50, 4)
    base.kit = small.kit = 1
    small.per_kit = 2
    project = Project(pallet=PalletSettings(100, 100, 10, 210), order=[base, small])
    for auto in (False, True):
        project.auto_quantity = auto
        pallets, rest = pack(project, control=SearchControl())
        assert len(pallets) == 1
        if not auto:
            assert rest == [0, 0]
        assert Counter(p.item for p in pallets[0]) == {0: 2, 1: 4}
        assert MaterialSupport(project, SearchControl()).minimum(pallets[0])[0] == 1
        layer = MixedLayer(project, pallets[0])
        assert not layer.warnings()
        assert union_all([layer.profile(p) for p in layer.placements]).area == pytest.approx(10000)
    project.auto_quantity = False
    small.quantity = 3
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [1, 1] and len(pallets[0]) == 3


def test_two_different_dxf_interlock_and_manual_repeat(tmp_path):
    left = profile(tmp_path/'left', [(0, 0), (90, 0), (40, 100), (0, 100)])
    right = profile(tmp_path/'right', [(0, 0), (60, 0), (10, 100), (0, 100)])
    project = Project(pallet=PalletSettings(100, 100, 0, 100), order=[left, right])
    for order in ([left, right], [right, left]):
        project.order = order
        pallets, rest = pack(project, control=SearchControl())
        assert len(pallets) == 1 and rest == [0, 0]
        assert any(p.half_turned or p.flipped for p in pallets[0])
        layer = MixedLayer(project, pallets[0])
        assert not layer.warnings()
        assert layer.positions() == pallets[0]
        assert mixed_scene(project, pallets[0], control=SearchControl()).bundle_count == 2
        repeated, rest = repeat_layer(project, layer.placements, control=SearchControl())
        assert repeated == pallets and not any(rest)


def test_closed_hole_is_unavailable(tmp_path):
    def draw(m):
        for a, b in [(0, 100), (20, 80)]:
            m.add_lwpolyline([(a, a), (b, a), (b, b), (a, b)], close=True)
    ring = item(100, 100, 100, 1)
    ring.bundle.mode = "polygonal_stack"
    ring.bundle.dxf_source = str(save_dxf(tmp_path, draw))
    project = Project(pallet=PalletSettings(100, 100, 0, 100), order=[ring, item(50, 50, 100, 1)])
    pallets, rest = pack(project, control=SearchControl())
    assert len(pallets) == 2 and not any(rest)
    for row in project.order:
        row.kit = 1
    assert pack(project, control=SearchControl()) == ([], [1, 1])
    from models.mixed_manual import Piece
    manual = MixedLayer(project, [])
    manual.placements.extend([Piece(0, 0), Piece(25, 25, item=1)])
    assert manual.inside_hole(True)
    manual.placements.pop()
    manual.z = 100
    manual.placements.append(Piece(25, 25, item=1))
    assert not manual.inside_hole(False)


def test_open_u_notch_and_separate_groups(tmp_path):
    base = profile(tmp_path/'u', [(0, 0), (120, 0), (120, 90), (100, 90), (100, 30),
                                  (20, 30), (20, 90), (0, 90)])
    small = item(60, 80, 100, 1)
    project = Project(pallet=PalletSettings(120, 90, 0, 100), order=[base, small])
    pallets, rest = pack(project, control=SearchControl())
    assert len(pallets) == 1 and not any(rest)
    assert not MixedLayer(project, pallets[0]).warnings()
    small.group = 2
    assert len(pack(project, control=SearchControl())[0]) == 2


def test_flip_only_when_enabled(tmp_path):
    left = profile(tmp_path/'left', [(0, 0), (90, 0), (40, 100), (0, 100)])
    right = profile(tmp_path/'right', [(0, 0), (10, 0), (60, 100), (0, 100)])
    project = Project(pallet=PalletSettings(100, 100, 0, 100), order=[left, right])
    left.bundle.mirror_enabled = right.bundle.mirror_enabled = False
    assert len(pack(project, control=SearchControl())[0]) == 2
    right.bundle.mirror_enabled = True
    pallets, rest = pack(project, control=SearchControl())
    assert len(pallets) == 1 and not any(rest)
    assert any(p.item == 1 and p.flipped for p in pallets[0])
    layer = MixedLayer(project, pallets[0])
    assert not layer.warnings() and layer.positions() == pallets[0]


def test_bounds_reserve_cutout_and_contour_releases_it(tmp_path):
    base = profile(tmp_path/'base', [(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)])
    project = Project(pallet=PalletSettings(100, 100, 10, 110), order=[base, item(60, 60, 100, 1)])
    for mode, count in (("dxf_bounds", 2), ("polygonal", 1), ("polygonal_stack", 1)):
        base.bundle.mode = mode
        pallets, rest = pack(project, control=SearchControl())
        assert len(pallets) == count and rest == [0, 0]


def test_single_layer_is_per_item_even_in_one_position_order(tmp_path):
    row = profile(tmp_path/'square', [(0, 0), (100, 0), (100, 100), (0, 100)], 3)
    project = Project(pallet=PalletSettings(100, 100, 10, 310), order=[row])
    for mode, count in (("polygonal", 3), ("polygonal_stack", 1), ("dxf_bounds", 1)):
        row.bundle.mode = mode
        pallets, rest = pack(project, control=SearchControl())
        assert len(pallets) == count and rest == [0]


def test_dense_repeated_contours_share_a_deck_with_another_product(tmp_path):
    # Synthetic L profile. The order exceeds the local contact search budget.
    row = profile(tmp_path/'dense', [(0, 0), (100, 0), (100, 30), (45, 30),
                                     (45, 100), (0, 100)], 205, 200)
    project = Project(pallet=PalletSettings(1200, 800, 144, 1800, 80),
                      order=[item(400, 300, 200, 1), row])
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1
    pallet = pallets[0]
    assert Counter(pos.item for pos in pallet) == {0: 1, 1: 205}
    assert {pos.z for pos in pallet} == {144, 344}
    assert MaterialSupport(project, SearchControl()).minimum(pallet)[0] == pytest.approx(1)
    layer = MixedLayer(project, pallet)
    for pieces in layer.groups.values():
        shapes = [layer.profile(piece) for piece in pieces]
        assert union_all(shapes).area == pytest.approx(sum(shape.area for shape in shapes))
        assert all(layer.envelope.buffer(1e-7).covers(shape) for shape in shapes)


def complementary_order(tmp_path, count):
    a = profile(tmp_path/'a', [(0, 0), (100, 0), (100, 40), (50, 40),
                               (50, 100), (0, 100)], count)
    b = profile(tmp_path/'b', [(0, 0), (50, 0), (50, 40), (100, 40),
                               (100, 100), (0, 100)], count)
    return Project(pallet=PalletSettings(1200, 800, 144, 344), order=[a, b])


@pytest.mark.parametrize("quantity, levels", [(64, 1), (128, 2)])
def test_complementary_profiles_repeat_without_wasted_deck(tmp_path, quantity, levels):
    project = complementary_order(tmp_path, quantity)
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1
    layer = MixedLayer(project, pallets[0])
    assert len(layer.groups) == levels
    for pieces in layer.groups.values():
        assert Counter(piece.item for piece in pieces) == {0: 64, 1: 64}
        shapes = [layer.profile(piece) for piece in pieces]
        assert sum(shape.area for shape in shapes) == pytest.approx(1200*800)
        assert union_all(shapes).equals(layer.pallet)
    if levels > 1:
        assert MaterialSupport(project, SearchControl()).minimum(pallets[0])[0] == pytest.approx(1)


def test_paired_kit_respects_single_layer_and_short_last_pallet(tmp_path):
    project = complementary_order(tmp_path, 99)
    first, second = project.order
    first.bundle.mode = "polygonal"
    first.kit = second.kit = 1
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0]
    assert [Counter(p.item for p in pallet) for pallet in pallets] == [{0: 64, 1: 64}, {0: 35, 1: 35}]
    assert all(p.z == 144 for pallet in pallets for p in pallet)
    project.auto_quantity = True
    pallets, _ = pack(project, control=SearchControl())
    assert len(pallets) == 1
    assert Counter(p.item for p in pallets[0]) == {0: 64, 1: 64}


@pytest.mark.parametrize("length,width", [(1150, 800), (800, 1150)])
@pytest.mark.parametrize("counts,kit", [((122, 122), 1), ((64, 56), 0)])
def test_free_edge_accepts_rotated_pairs_or_single_positions(tmp_path, length, width, counts, kit):
    project = complementary_order(tmp_path, counts[0])
    project.pallet.length_mm = length
    project.pallet.width_mm = width
    project.order[1].quantity = counts[1]
    for row in project.order:
        row.kit = kit
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1
    pallet = pallets[0]
    assert Counter(pos.item for pos in pallet) == dict(enumerate(counts))
    layer = MixedLayer(project, pallet)
    assert len(layer.groups) == (2 if kit else 1)
    for pieces in layer.groups.values():
        shapes = [layer.profile(piece) for piece in pieces]
        merged = union_all(shapes)
        assert merged.area == pytest.approx(sum(shape.area for shape in shapes))
        assert layer.pallet.covers(merged)
        if kit:
            assert Counter(piece.item for piece in pieces) == {0: 61, 1: 61}
    if kit:
        assert MaterialSupport(project, SearchControl()).minimum(pallet)[0] == pytest.approx(1)


def assert_full_mixed_deck(project, pallets):
    assert len(pallets) == 1
    layer = MixedLayer(project, pallets[0])
    assert len(layer.groups) == 2
    for pieces in layer.groups.values():
        shapes = [layer.profile(piece) for piece in pieces]
        assert sum(shape.area for shape in shapes) == pytest.approx(layer.pallet.area)
        assert union_all(shapes).equals(layer.pallet)
    assert MaterialSupport(project, SearchControl()).minimum(pallets[0])[0] == pytest.approx(1)


@pytest.mark.parametrize("transpose", [False, True])
def test_three_profiles_fill_one_pallet_with_kit(tmp_path, transpose):
    project = complementary_order(tmp_path, 112)
    project.order[0].kit = project.order[1].kit = 1
    project.order.append(profile(tmp_path/'third', [(0, 0), (100, 0), (100, 150), (0, 150)], 16))
    if transpose:
        project.pallet.length_mm, project.pallet.width_mm = 800, 1200
        project.order.reverse()
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0, 0]
    assert_full_mixed_deck(project, pallets)
    assert Counter(pos.item for pos in pallets[0]) == {i: row.quantity for i, row in enumerate(project.order)}


def test_four_distinct_notches_choose_two_compatible_pairs(tmp_path):
    project = complementary_order(tmp_path, 64)
    project.order += [
        profile(tmp_path/'third', [(0, 0), (100, 0), (100, 30), (50, 30), (50, 100), (0, 100)], 64),
        profile(tmp_path/'fourth', [(0, 0), (50, 0), (50, 30), (100, 30), (100, 100), (0, 100)], 64)]
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0]*4
    assert_full_mixed_deck(project, pallets)
    assert Counter(pos.item for pos in pallets[0]) == {i: 64 for i in range(4)}


@pytest.mark.parametrize("auto", [False, True])
def test_mixed_pair_keeps_surplus_ids_and_deck_restriction(tmp_path, auto):
    from optimization.mixed_contours import _Search, _multi_pairs

    project = complementary_order(tmp_path, 67)
    project.order[0].bundle.mode = "polygonal"
    project.order[1].quantity = 64
    project.order.append(item(50, 50, 50, 2))
    project.auto_quantity = auto
    pallets, rest = next(_multi_pairs(_Search(project, SearchControl())))
    assert all(pos.z == 144 for pallet in pallets for pos in pallet if pos.item == 0)
    if auto:
        assert len(pallets) == 1 and rest == [67, 64, 2]
    else:
        assert rest == [0, 0, 0]
        assert Counter(pos.item for pallet in pallets for pos in pallet) == {0: 67, 1: 64, 2: 2}


def triple_order(tmp_path, count):
    outer = profile(tmp_path/'outer', [(0, 0), (100, 0), (100, 100), (85, 100),
                                       (85, 40), (15, 40), (15, 100), (0, 100)], count)
    left = profile(tmp_path/'left', [(0, 0), (30, 0), (30, 60), (0, 60)], count)
    right = profile(tmp_path/'right', [(0, 0), (60, 0), (60, 40), (0, 40)], count)
    return Project(pallet=PalletSettings(1200, 800, 144, 344), order=[outer, left, right])


@pytest.mark.parametrize("kit", [False, True])
def test_three_profiles_fill_one_open_cutout(tmp_path, kit):
    project = triple_order(tmp_path, 192)
    if kit:
        project.order.reverse()
        for row in project.order:
            row.kit = 1
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0, 0]
    assert_full_mixed_deck(project, pallets)
    for pieces in MixedLayer(project, pallets[0]).groups.values():
        assert Counter(piece.item for piece in pieces) == {0: 96, 1: 96, 2: 96}


def test_triple_keeps_single_layer_member_on_deck(tmp_path):
    project = triple_order(tmp_path, 97)
    for row in project.order:
        row.kit = 1
    project.order[2].bundle.mode = "polygonal"
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0, 0]
    assert [len(pallet) for pallet in pallets] == [288, 3]
    assert all(pos.z == 144 for pallet in pallets for pos in pallet)
    project.auto_quantity = True
    pallets, _ = pack(project, control=SearchControl())
    assert len(pallets) == 1
    assert Counter(pos.item for pos in pallets[0]) == {0: 96, 1: 96, 2: 96}


@pytest.mark.parametrize("auto,kit", [(False, 0), (True, 1)])
def test_opposed_pairs_reduce_overhang_without_intersection(tmp_path, auto, kit):
    a = profile(tmp_path/'shape', [(0, 50), (100, 50), (100, 0), (410, 0),
                                   (410, 50), (510, 50), (510, 550), (410, 550),
                                   (410, 600), (100, 600), (100, 550), (0, 550)], 4)
    b = item(420, 550, 100, 4)
    a.kit = b.kit = kit
    project = Project(pallet=PalletSettings(1200, 800, 144, 344, 100),
                      order=[a, b], auto_quantity=auto)
    pallets, rest = pack(project, control=SearchControl())
    assert len(pallets) == 1
    if not auto:
        assert rest == [0, 0]
    layer = MixedLayer(project, pallets[0])
    assert len(layer.groups) == 2
    for pieces in layer.groups.values():
        assert Counter(piece.item for piece in pieces) == {0: 2, 1: 2}
        shapes = [layer.profile(piece) for piece in pieces]
        merged = union_all(shapes)
        assert merged.bounds == pytest.approx((25, -65, 1175, 865))
        assert merged.area == pytest.approx(sum(shape.area for shape in shapes))


@pytest.mark.parametrize("reverse", [False, True])
def test_opposed_pairs_slide_until_shoulders_clear(tmp_path, reverse):
    # The shoulders are 40 mm deep, but the two heights differ by 50 mm.
    # An unshifted diagonal intersects. Separating by 10 mm frees both tips.
    a = profile(tmp_path/'tips', [(0, 40), (70, 40), (70, 0), (440, 0),
                                  (440, 40), (510, 40), (510, 560), (440, 560),
                                  (440, 600), (70, 600), (70, 560), (0, 560)], 2)
    b = item(420, 550, 100, 2)
    project = Project(pallet=PalletSettings(1200, 800, 144, 244, 100),
                      order=[b, a] if reverse else [a, b])
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1
    layer = MixedLayer(project, pallets[0])
    shapes = [layer.profile(piece) for piece in layer.placements]
    assert len(shapes) == 4
    assert not any(piece.half_turned or piece.flipped for piece in layer.placements)
    assert union_all(shapes).bounds == pytest.approx((20, -65, 1180, 865), abs=1e-5)
    for i, shape in enumerate(shapes):
        assert all(shape.intersection(other).area < 1e-8 for other in shapes[:i])


def test_diagonal_rejects_oversized_block_before_intersections(tmp_path, monkeypatch):
    from optimization import mixed_contours as contours

    a = profile(tmp_path/'large', [(0, 0), (80, 0), (80, 70), (0, 80)], 2)
    b = item(50, 50, 100, 2)
    project = Project(pallet=PalletSettings(150, 100, 10, 110, 0), order=[a, b])
    search = contours._Search(project, SearchControl())
    monkeypatch.setattr(contours, "_pair_clearance", lambda *args: pytest.fail("oversized pair"))
    assert contours._opposed_pairs(search) is None


@pytest.mark.parametrize("reverse", [False, True])
def test_separate_axis_contacts_fill_six_recesses(tmp_path, reverse):
    # The square touches two separate shoulders. Neither has a corner at (50, 50).
    a = profile(tmp_path/'recess', [(0, 0), (100, 0), (100, 20), (90, 20),
                                    (90, 50), (70, 50), (70, 30), (30, 30), (30, 70),
                                    (50, 70), (50, 90), (20, 90), (20, 100), (0, 100)], 6)
    b = item(50, 50, 100, 6)
    a.kit = b.kit = 1
    a.bundle.mirror_enabled = False
    project = Project(pallet=PalletSettings(300, 200, 10, 110, 0),
                      order=[b, a] if reverse else [a, b])
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1
    assert Counter(p.item for p in pallets[0]) == {0: 6, 1: 6}
    assert not any(p.flipped for p in pallets[0])
    layer = MixedLayer(project, pallets[0])
    shapes = [layer.profile(p) for p in layer.placements]
    assert union_all(shapes).bounds == pytest.approx((0, 0, 300, 200))
    assert union_all(shapes).area == pytest.approx(sum(g.area for g in shapes), abs=1e-7)


@pytest.mark.parametrize("auto", [False, True])
def test_repeat_diagonal_block_at_exact_pitch(tmp_path, auto):
    a = profile(tmp_path/'tips', [(0, 40), (70, 40), (70, 0), (440, 0),
                                  (440, 40), (510, 40), (510, 560), (440, 560),
                                  (440, 600), (70, 600), (70, 560), (0, 560)], 4)
    b = item(420, 550, 100, 4)
    a.kit = b.kit = 1
    project = Project(pallet=PalletSettings(2320, 930, 144, 244, 0),
                      order=[a, b], auto_quantity=auto)
    pallets, rest = pack(project, control=SearchControl())
    assert len(pallets) == 1
    assert Counter(p.item for p in pallets[0]) == {0: 4, 1: 4}
    layer = MixedLayer(project, pallets[0])
    shapes = [layer.profile(p) for p in layer.placements]
    assert union_all(shapes).bounds == pytest.approx((0, 0, 2320, 930))
    assert union_all(shapes).area == pytest.approx(sum(g.area for g in shapes), abs=1e-7)


@pytest.mark.parametrize("auto", [False, True])
def test_axis_pair_in_three_item_order_with_loose_strip(tmp_path, auto):
    outer = profile(tmp_path/'outer', [(0, 0), (100, 0), (100, 20), (90, 20),
                                      (90, 50), (70, 50), (70, 30), (30, 30), (30, 70),
                                      (50, 70), (50, 90), (20, 90), (20, 100), (0, 100)], 12)
    square = item(50, 50, 100, 12)
    outer.kit = square.kit = 1
    project = Project(pallet=PalletSettings(300, 240, 10, 210, 0),
                      order=[item(100, 20, 100, 12), outer, square], auto_quantity=auto)
    pallets, rest = pack(project, control=SearchControl())
    if not auto:
        assert rest == [0]*3
    assert len(pallets) == 1
    assert Counter(pos.item for pos in pallets[0]) == {0: 12, 1: 12, 2: 12}
    layer = MixedLayer(project, pallets[0])
    for pieces in layer.groups.values():
        shapes = [layer.profile(piece) for piece in pieces]
        merged = union_all(shapes)
        assert layer.pallet.covers(merged)
        assert merged.area == pytest.approx(sum(shape.area for shape in shapes))
    assert MaterialSupport(project, SearchControl()).minimum(pallets[0])[0] == pytest.approx(1)


@pytest.mark.parametrize("auto,reverse,strip", [(False, False, False), (False, True, False),
                                                (True, True, False), (False, False, True)])
def test_four_item_kit_fills_one_open_cutout(tmp_path, auto, reverse, strip):
    outer = profile(tmp_path/'frame', [(0, 0), (100, 0), (100, 100), (85, 100),
                                       (85, 40), (15, 40), (15, 100), (0, 100)], 12)
    rows = [outer] + [item(width, 60, 100, 12) for width in (15, 25, 30)]
    for row in rows:
        row.kit = 1
    if reverse:
        rows.reverse()
    expected = {i: 6 for i in range(4)}
    if strip:
        rows.append(item(300, 20, 100, 2))
        expected[4] = 1
    project = Project(pallet=PalletSettings(300, 220 if strip else 200, 10, 210, 0),
                      order=rows, auto_quantity=auto)
    pallets, rest = pack(project, control=SearchControl())
    if not auto:
        assert rest == [0]*len(rows)
    assert_full_mixed_deck(project, pallets)
    for pieces in MixedLayer(project, pallets[0]).groups.values():
        assert Counter(piece.item for piece in pieces) == expected


@pytest.mark.parametrize("mirror, levels", [(True, 1), (False, 1), (False, 2)])
def test_mixed_t_groups_close_central_space(tmp_path, mirror, levels):
    row = profile(tmp_path/'t', [(0, 250), (0, 350), (350, 350), (350, 250),
                                 (250, 250), (250, 0), (100, 0), (100, 250)], 8*levels)
    row.bundle.mirror_enabled = mirror
    project = Project(pallet=PalletSettings(1200, 800, 0, 100*levels), order=[row])
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0] and len(pallets) == 1 and len(pallets[0]) == 8*levels
    if levels > 1:
        assert MaterialSupport(project, SearchControl()).minimum(pallets[0])[0] == pytest.approx(1)
    layer = MixedLayer(project, pallets[0])
    assert not layer.warnings()
    parts = [layer.profile(p) for p in layer.placements]
    assert union_all(parts).envelope.area <= 1200 * 600 + 1e-7
    assert mirror or not any(p.flipped for p in pallets[0])


def test_dense_pallets_share_last_pallet_with_rectangle_remainder(tmp_path):
    contour = profile(tmp_path/'step', [(0, 0), (312.5, 0), (312.5, 125),
                                       (250, 125), (250, 250), (0, 250)], 400, 200)
    rectangle = item(351, 300, 200, 200)
    project = Project(pallet=PalletSettings(1200, 800, 144, 1800), order=[contour, rectangle])
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 8
    assert Counter(pos.item for pallet in pallets for pos in pallet) == {0: 400, 1: 200}
    assert sum(len(pallet) == 96 and all(pos.item == 0 for pos in pallet)
               for pallet in pallets) == 4
    assert Counter(pos.item for pos in pallets[-1]) == {0: 16, 1: 8}
    audit = MaterialSupport(project, SearchControl())
    assert all(audit.minimum(pallet)[0] >= 0.95 for pallet in pallets)


def test_tail_merge_checks_material_under_rectangle(tmp_path):
    from optimization.mixed import Placement
    from optimization.mixed_contours import _Search, _merge_tails

    lower = profile(tmp_path/'notch', [(0, 0), (100, 0), (100, 40), (40, 40),
                                       (40, 100), (0, 100)], height=120)
    project = Project(pallet=PalletSettings(100, 100, 0, 220),
                      order=[lower, item(100, 100, 100, 1)])
    pallets = [[Placement(i, 0, 0, 0, False)] for i in range(2)]
    _merge_tails(_Search(project, SearchControl()), pallets, 0)
    assert len(pallets) == 2
    # The L supports 64% of the rectangle.
    project.optimization.minimum_support_percent = 64
    _merge_tails(_Search(project, SearchControl()), pallets, 0)
    assert len(pallets) == 1
    assert MaterialSupport(project, SearchControl()).minimum(pallets[0])[0] == pytest.approx(0.64)
