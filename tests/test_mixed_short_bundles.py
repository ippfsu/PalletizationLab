from collections import Counter
from dataclasses import astuple, replace

import pytest

from gui.mixed_manual import MixedDialog
from models.mixed_manual import MixedLayer, Piece
from models.project import BundleSettings, OrderItem, PalletSettings, Project
from optimization.mixed import Placement, pack, repeat_current, repeat_layer
from optimization.search_control import SearchControl
from optimization.short_bundles import CoveredBundle, assign, finish_group
from optimization.truck import mixed_load
from reports.data import mixed_pallets
from reports.steps import installation, step_documents
from storage.results import inputs, read_mixed, seal
from tests.test_defaults_export import app
from tests.test_mixed_contours import profile
from visualization.pallet_scene import mixed_scene


def example(*, kit=0, equal=False):
    a = OrderItem("А", 1, BundleSettings("rectangular", 400, 300, 10, 10), kit=kit)
    a.set_boxes(7)
    b = OrderItem("Б", 1, replace(a.bundle) if equal else
                  BundleSettings("rectangular", 200, 150, 10, 10), kit=kit)
    return Project(pallet=PalletSettings(400, 300, 144, 344), order=[a, b])


def test_covered_short_repacked_before_export(app):
    project = example()
    control = SearchControl()
    pallets, rest = pack(project, control=control)
    assert rest == [0, 0] and len(pallets) == 2
    data = list(mixed_pallets(project, pallets))
    assert sorted((d.boxes, d.height_mm) for d in data) == [(7, 214), (10, 244)]
    for pallet, sheet in zip(pallets, data):
        assert len(pallet) == 1 and len(step_documents(sheet, project)) == 1
        load = mixed_load(project, pallet, control=control)
        scene = mixed_scene(project, pallet, control=control)
        assert load.height_mm == sheet.height_mm == 144 + scene.batches[0].size[2]
        assert load.boxes == sheet.boxes


def test_reverse_stack_for_whole_kit_and_reject_impossible_kit():
    project = example(kit=1, equal=True)
    (pallet,), rest = pack(project, control=SearchControl())
    assert rest == [0, 0]
    assert [(p.item, p.z, p.short_boxes) for p in pallet] == [(1, 144, 0), (0, 244, 7)]
    data, = mixed_pallets(project, [pallet])
    assert installation(data, project).height_mm == 314
    impossible = example(kit=1)
    impossible.order.reverse()
    with pytest.raises(ValueError, match="позиции № 2"):
        pack(impossible, control=SearchControl())


def test_each_exact_row_has_its_own_top_and_auto_uses_full_bundles():
    project = example(equal=True)
    project.pallet.length_mm = 800
    project.order[0].set_boxes(17)
    project.order[1].set_boxes(13)
    (pallet,), rest = pack(project, control=SearchControl())
    assert rest == [0, 0]
    assert sorted((p.item, p.short_boxes) for p in pallet if p.short_boxes) == [(0, 7), (1, 3)]
    data, = mixed_pallets(project, [pallet])
    assert installation(data, project).boxes == 30
    project.auto_quantity = True
    (pallet,), _ = pack(project, control=SearchControl())
    assert len(pallet) == 4 and all(not p.short_boxes for p in pallet)


def test_partial_is_last_across_pallets_and_template_repetitions():
    project = example()
    project.order = project.order[:1]
    project.order[0].set_boxes(27)
    template = [Piece(0, 0, short_boxes=7)]
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert rest == [0] and [[p.short_boxes for p in deck] for deck in pallets] == [[0, 0], [7]]
    updated, _ = repeat_current(project, pallets, 2, template, control=SearchControl())
    assert updated == pallets
    assert assign(project, pallets[1], Counter({0: 1}))[0].short_boxes == 0


def test_manual_forbids_even_a_bridge_above_short_and_allows_neighbour(app):
    project = example()
    project.pallet.length_mm = 800
    project.order[1].quantity = 2
    project.optimization.minimum_support_percent = 50
    positions = [Placement(0, 0, 0, 144, False), Placement(1, 400, 0, 144, False),
                 Placement(1, 300, 0, 244, False)]
    dialog = MixedDialog(project, positions)
    dialog.repeat.setChecked(False)
    assert not dialog.apply_button.isEnabled()
    assert "неполной пачки" in dialog.report.message()
    dialog.layer.groups[244][0] = Piece(400, 0, item=1)
    dialog.update_note()
    assert dialog.apply_button.isEnabled()
    assert dialog.layer.positions()[0].short_boxes == 7
    assert dialog.layer.top(144, dialog.layer.placements[0]) == 214
    dialog.close()


def test_notch_in_dxf_is_not_material(tmp_path):
    a = profile(tmp_path/'angle', [(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)])
    a.bundle.boxes_per_bundle = 10
    a.bundle.single_box_height_mm = 10
    a.set_boxes(7)
    b = OrderItem("Б", 2, BundleSettings("rectangular", 60, 60, 10, 10))
    project = Project(pallet=PalletSettings(100, 100, 0, 200), order=[a, b])
    pallet = [Placement(0, 0, 0, 0, False), Placement(1, 40, 40, 0, False),
              Placement(1, 40, 40, 100, False)]
    marked = assign(project, pallet, Counter())
    assert marked[0].short_boxes == 7 and not MixedLayer(project, marked).warnings()
    with pytest.raises(CoveredBundle):
        assign(project, [*marked[:2], replace(marked[2], x=39)], Counter())


def test_legacy_positions_migrate_without_changing_coordinates():
    project = example(equal=True)
    old = [Placement(1, 0, 0, 144, False), Placement(0, 0, 0, 244, False)]
    project.results["mixed"] = seal(inputs(project, mixed=True), {
        "pallets": [[astuple(p)[:7] for p in old]], "contacts": [None], "template": [], "number": 1})
    (pallet,), *_ = read_mixed(project)
    assert assign(project, pallet, Counter()) == [old[0], replace(old[1], short_boxes=7)]


def test_timeout_preserves_valid_results_and_returns_unsafe_pallet_to_remainder():
    project = example()
    control = SearchControl(limit_seconds=0)
    a, b = Placement(0, 0, 0, 144, False), Placement(1, 0, 0, 244, False)
    rest = [0, 0]
    assert finish_group(project, [[a, b]], rest, control, manual=False) == []
    assert rest == [1, 1]
    assert finish_group(project, [[a]], [0, 1], control, manual=False)[0][0].short_boxes == 7


def test_legacy_covered_pallet_opens_for_review_until_recalculated(app):
    from gui.pallet_export import selected_mixed_data
    from main import MainWindow
    from tests.test_manual_workspace import wait_for_calculation

    window = MainWindow()
    window.project.order = example().order
    page = window.mixed_page
    page.load()
    project = window.project
    original = [Placement(0, 0, 0, 144, False), Placement(1, 0, 0, 244, False)]
    project.results["mixed"] = seal(inputs(project, mixed=True), {
        "pallets": [[astuple(p)[:7] for p in original]], "contacts": [None], "template": [],
        "number": 1, "layer": 0, "reason": ""})
    page.restore()
    wait_for_calculation(window)
    assert page.pallets == [original] and "Только просмотр" in page.info.text()
    assert not page.export_steps.isEnabled() and not page.export_card.isEnabled()
    assert not window.truck_page.mixed_source
    with pytest.raises(ValueError, match="Пересчитайте|пересчитайте"):
        selected_mixed_data(page)
    page.calculate()
    wait_for_calculation(window)
    assert not page.blocked and page.export_steps.isEnabled()
    assert selected_mixed_data(page).boxes == 17 and window.truck_page.mixed_source
    window.close()


def test_only_short_bundle_fits_exact_height_and_separate_insets():
    project = example()
    project.order = project.order[:1]
    project.pallet = PalletSettings(420, 340, 144, 214, -10, -20)
    (pallet,), rest = pack(project, control=SearchControl())
    assert rest == [0] and pallet == [Placement(0, 10, 20, 144, False, short_boxes=7)]
    assert project.order[0].bundle.boxes_per_bundle == 10
    assert installation(next(mixed_pallets(project, [pallet])), project).height_mm == 214
    project.pallet.max_total_height_mm = 213
    assert pack(project, control=SearchControl()) == ([], [1])


def test_local_repeat_from_empty_pallet_uses_actual_height(app):
    from functools import partial
    from main import MainWindow
    from tests.test_manual_workspace import wait_for_calculation

    window = MainWindow()
    window.project.order = example().order[:1]
    page = window.mixed_page
    page.load()
    project = window.project
    calculate = partial(repeat_current, project, [[]], 1, [Piece(0, 0)])
    page.run_layout(project, calculate, local_edit=True)
    wait_for_calculation(window)
    assert page.pallets[0][0].short_boxes == 7
    assert page.loads[0].height_mm == 214
    window.close()


@pytest.mark.parametrize("limit, expected", [(313, 2), (314, 1), (344, 1)])
def test_last_short_uses_actual_headroom(limit, expected):
    project = example()
    project.order = project.order[:1]
    project.order[0].set_boxes(17)
    project.pallet.max_total_height_mm = limit
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0] and len(pallets) == expected
    assert [p.short_boxes for pallet in pallets for p in pallet] == [0, 7]
    assert all(not MixedLayer(project, pallet).validate().errors for pallet in pallets)
    sheets = list(mixed_pallets(project, pallets))
    assert sum(sheet.boxes for sheet in sheets) == 17
    assert sheets[-1].height_mm == (314 if expected == 1 else 214)


@pytest.mark.parametrize("kit", [0, 1])
def test_two_rows_at_exact_group_limit(kit):
    project = example(kit=kit, equal=True)
    project.pallet = PalletSettings(420, 340, 144, 500)
    project.group_limits["1"] = PalletSettings(420, 340, 144, 314, -10, -20).limits()
    (pallet,), rest = pack(project, control=SearchControl())
    assert rest == [0, 0]
    assert pallet == [Placement(1, 10, 20, 144, False), Placement(0, 10, 20, 244, False, short_boxes=7)]
    sheet, = mixed_pallets(project, [pallet])
    load = mixed_load(project, pallet, control=SearchControl())
    assert load.height_mm == sheet.height_mm == 314
    assert load.boxes == sheet.boxes == 17

    project.group_limits["1"] = replace(project.group_limits["1"], max_total_height_mm=313)
    pallets, rest = pack(project, control=SearchControl())
    if kit:
        assert not pallets and rest == [1, 1]
    else:
        assert len(pallets) == 2 and rest == [0, 0]


@pytest.mark.parametrize("kit", [0, 1])
def test_two_short_tops_with_different_heights(kit, app):
    project = example(kit=kit, equal=True)
    project.pallet = PalletSettings(800, 300, 144, 314)
    project.order[0].set_boxes(17)
    project.order[1].set_boxes(13)
    (pallet,), rest = pack(project, control=SearchControl())
    assert rest == [0, 0]
    assert sorted((p.item, p.z, p.short_boxes) for p in pallet) == [
        (0, 144, 0), (0, 244, 7), (1, 144, 0), (1, 244, 3)]
    dialog = MixedDialog(project, pallet)
    dialog.repeat.setChecked(False)
    assert dialog.apply_button.isEnabled()
    assert dialog.layer.positions() == pallet
    dialog.close()
    sheet, = mixed_pallets(project, [pallet])
    assert (sheet.boxes, sheet.height_mm) == (30, 314)


def test_short_kit_respects_ratio_and_leaves_excess_in_remainder():
    project = example(kit=1, equal=True)
    project.pallet.max_total_height_mm = 414
    project.order[0].set_boxes(17)
    project.order[0].per_kit = 2
    project.order[1].set_boxes(20)
    (pallet,), rest = pack(project, control=SearchControl())
    assert rest == [0, 1]
    assert Counter(p.item for p in pallet) == {0: 2, 1: 1}
    assert (pallet[-1].item, pallet[-1].z, pallet[-1].short_boxes) == (0, 344, 7)
    assert not MixedLayer(project, pallet).validate().errors


def test_smaller_short_bundle_centred_on_full_kit_member():
    project = example(kit=1)
    project.pallet.max_total_height_mm = 314
    project.order[0].set_boxes(10)
    project.order[1].set_boxes(7)
    (pallet,), rest = pack(project, control=SearchControl())
    assert rest == [0, 0]
    assert pallet[-1] == Placement(1, 100, 75, 244, False, short_boxes=7)


def test_merge_last_two_pallets_counts_earlier_kits_once():
    project = example(kit=1, equal=True)
    project.pallet = PalletSettings(800, 300, 144, 314)
    project.order[0].set_boxes(27)
    project.order[1].set_boxes(23)
    (first, last), rest = pack(project, control=SearchControl())
    assert rest == [0, 0]
    assert Counter(p.item for p in first) == {0: 1, 1: 1}
    assert all(not p.short_boxes for p in first)
    assert sorted(p.short_boxes for p in last) == [0, 0, 3, 7]
    assert [s.boxes for s in mixed_pallets(project, [first, last])] == [20, 30]


def test_short_height_retry_preserves_template_vertical_mode_and_timeout():
    project = example(equal=True)
    project.pallet.max_total_height_mm = 314
    pallets, rest = repeat_layer(project, [Piece(0, 0, item=1)], control=SearchControl())
    assert len(pallets) == 2 and rest == [0, 0]
    control = SearchControl(limit_seconds=0)
    assert finish_group(project, pallets, rest, control, manual=False) == pallets
    assert control.stop_reason and rest == [0, 0]
    project.optimization.layer_mode = "vertical"
    separate, rest = pack(project, control=SearchControl())
    assert len(separate) == 2 and rest == [0, 0]


def test_kit_with_two_short_tops_cannot_share_a_single_stack():
    project = example(kit=1, equal=True)
    project.order[1].set_boxes(3)
    project.pallet.max_total_height_mm = 314
    assert pack(project, control=SearchControl()) == ([], [1, 1])
    project.pallet.max_total_height_mm = 344
    with pytest.raises(ValueError, match="нет свободного места сверху"):
        pack(project, control=SearchControl())


@pytest.mark.parametrize("limit, expected", [(313, 2), (314, 1)])
def test_repeat_short_top_preserves_template_and_local_stock(limit, expected):
    project = example()
    project.order = project.order[:1]
    project.order[0].set_boxes(17)
    project.pallet = PalletSettings(350, 460, 144, limit, -10, -20)
    template = [Piece(15, 25, True, half_turned=True)]
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert len(pallets) == expected and rest == [0]
    assert [p.short_boxes for pallet in pallets for p in pallet] == [0, 7]
    for pallet in pallets:
        assert all((p.x, p.y, p.rotated, p.half_turned) == (15, 25, True, True) for p in pallet)
        assert not MixedLayer(project, pallet).validate().errors
    local, _ = repeat_current(project, [[]], 1, template, control=SearchControl())
    assert local == pallets[:1]
    assert mixed_load(project, local[0], control=SearchControl()).boxes == (17 if limit == 314 else 10)


def test_repeat_short_stays_on_last_pallet_with_stock_reserved():
    project = example()
    project.order = project.order[:1]
    project.order[0].set_boxes(27)
    project.pallet.max_total_height_mm = 314
    template = [Piece(0, 0)]
    full = Placement(0, 0, 0, 144, False)
    first, _ = repeat_current(project, [[full], [full]], 1, template, control=SearchControl())
    assert first == [[full], [full]]
    last, _ = repeat_current(project, first, 2, template, control=SearchControl())
    assert last == [[full], [full, replace(full, z=244, short_boxes=7)]]
    assert repeat_layer(project, template, control=SearchControl()) == (last, [0])
    assert [s.boxes for s in mixed_pallets(project, last)] == [10, 17]


def test_repeat_two_rows_with_independent_short_tops(app):
    project = example(equal=True)
    project.pallet = PalletSettings(800, 300, 144, 314)
    project.order[0].set_boxes(17)
    project.order[1].set_boxes(13)
    template = [Piece(400, 0), Piece(0, 0, item=1)]
    (pallet,), rest = repeat_layer(project, template, control=SearchControl())
    assert rest == [0, 0]
    assert [(p.x, p.z, p.short_boxes) for p in pallet] == [
        (400, 144, 0), (0, 144, 0), (400, 244, 7), (0, 244, 3)]
    dialog = MixedDialog(project, pallet)
    dialog.repeat.setChecked(False)
    assert dialog.apply_button.isEnabled() and dialog.layer.positions() == pallet
    dialog.close()


def test_automatic_extra_cannot_use_short_template_top():
    project = example()
    project.order[0].set_boxes(17)
    project.pallet.max_total_height_mm = 444
    (first, second), rest = repeat_layer(project, [Piece(0, 0)], control=SearchControl())
    assert rest == [0, 0]
    assert [(p.item, p.short_boxes) for p in first] == [(0, 0), (0, 7)]
    assert len(second) == 1 and second[0].item == 1 and second[0].z == 144


@pytest.mark.parametrize("limit, expected", [(313, 2), (314, 1)])
def test_repeat_kit_short_height_only_for_last_copy(limit, expected):
    project = example(kit=1, equal=True)
    project.pallet = PalletSettings(800, 300, 144, limit)
    project.order[0].set_boxes(17)
    project.order[1].set_boxes(13)
    template = [Piece(400, 0), Piece(0, 0, item=1)]
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert len(pallets) == expected and rest == [0, 0]
    for number, pallet in enumerate(pallets, 1):
        assert Counter(p.item for p in pallet) == {0: 2//expected, 1: 2//expected}
        assert all(p.x == (400 if p.item == 0 else 0) for p in pallet)
        assert not MixedLayer(project, pallet).validate().errors
        updated, _ = repeat_current(project, pallets, number, template, control=SearchControl())
        assert updated == pallets
    assert [(p.item, p.short_boxes) for d in pallets for p in d] == [(0, 0), (1, 0), (0, 7), (1, 3)]
    local, _ = repeat_current(project, [[]], 1, template, control=SearchControl())
    assert local == pallets[:1]


def test_repeat_kit_two_to_one_does_not_shorten_unfinished_row():
    project = example(kit=1, equal=True)
    project.pallet = PalletSettings(800, 300, 144, 314)
    project.order[0].per_kit = 2
    project.order[0].set_boxes(17)
    project.order[1].set_boxes(13)
    template = [Piece(0, 0), Piece(400, 0, item=1)]
    (pallet,), rest = repeat_layer(project, template, control=SearchControl())
    assert rest == [0, 1]
    assert [(p.item, p.short_boxes) for p in pallet] == [(0, 0), (1, 0), (0, 7)]
    project.pallet.max_total_height_mm = 313
    assert repeat_layer(project, template, control=SearchControl()) == ([], [2, 2])


@pytest.mark.parametrize("kit", [0, 1])
def test_repeat_nested_dxf_short_tops(tmp_path, kit):
    angle = profile(tmp_path/'angle', [(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)])
    angle.bundle.boxes_per_bundle = 10
    angle.bundle.single_box_height_mm = 10
    angle.kit = kit
    angle.set_boxes(17)
    inset = OrderItem("Вставка", 1, BundleSettings("rectangular", 60, 60, 10, 10), kit=kit)
    inset.set_boxes(13)
    project = Project(pallet=PalletSettings(100, 100, 144, 314), order=[angle, inset])
    template = [Piece(0, 0), Piece(40, 40, item=1)]
    (pallet,), rest = repeat_layer(project, template, control=SearchControl())
    assert rest == [0, 0]
    assert [(p.x, p.y, p.z, p.short_boxes) for p in pallet] == [
        (0, 0, 144, 0), (40, 40, 144, 0), (0, 0, 244, 7), (40, 40, 244, 3)]
    assert not MixedLayer(project, pallet).validate().errors
    assert repeat_current(project, [[]], 1, template, control=SearchControl())[0] == [pallet]
    sheet, = mixed_pallets(project, [pallet])
    assert (sheet.boxes, sheet.height_mm) == (30, 314)
    project.pallet.max_total_height_mm = 313
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert len(pallets) == 2 and rest == [0, 0]
    assert all(not MixedLayer(project, deck).validate().errors for deck in pallets)


@pytest.mark.parametrize("mode, expected", [("dxf_bounds", 1), ("polygonal_stack", 1), ("polygonal", 2)])
def test_short_dxf_repeat_respects_stacking_mode(tmp_path, mode, expected):
    row = profile(tmp_path/'angle', [(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)])
    row.bundle.mode = mode
    row.bundle.boxes_per_bundle = 10
    row.bundle.single_box_height_mm = 10
    row.set_boxes(17)
    project = Project(pallet=PalletSettings(100, 100, 144, 314), order=[row])
    template = [Piece(0, 0, True, flipped=True)]
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert len(pallets) == expected and rest == [0]
    assert [p.short_boxes for deck in pallets for p in deck] == [0, 7]
    assert all(p.rotated and p.flipped for deck in pallets for p in deck)
    assert all(not MixedLayer(project, deck).validate().errors for deck in pallets)


@pytest.mark.parametrize("manual", [0, 1])
@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("limit, expected", [(313, [(20, 244), (10, 214)]), (314, [(30, 314)])])
def test_complete_partial_kit_template(tmp_path, manual, nested, limit, expected):
    project = example(kit=1, equal=True)
    project.pallet = PalletSettings(800, 300, 144, limit)
    pieces = [Piece(400, 0), Piece(0, 0, item=1)]
    if nested:
        angle = profile(tmp_path/'angle', [(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)])
        angle.bundle.boxes_per_bundle = 10
        angle.bundle.single_box_height_mm = 10
        angle.kit = 1
        project.order[0] = angle
        project.order[1].bundle = BundleSettings("rectangular", 60, 60, 10, 10)
        project.pallet = PalletSettings(100, 100, 144, limit)
        pieces = [Piece(0, 0), Piece(40, 40, item=1)]
    project.order[0].set_boxes(17)
    project.order[1].set_boxes(13)
    template = [pieces[manual]]
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert rest == [0, 0]
    assert [(s.boxes, s.height_mm) for s in mixed_pallets(project, pallets)] == expected
    for i, piece in enumerate(pieces):
        stack = [p for deck in pallets for p in deck if p.item == i]
        assert [p.short_boxes for p in stack] == [0, (7, 3)[i]]
        assert all((p.x, p.y) == (piece.x_mm, piece.y_mm) for p in stack)
    for n, deck in enumerate(pallets, 1):
        assert not MixedLayer(project, deck).validate().errors
        assert repeat_current(project, pallets, n, template, control=SearchControl())[0] == pallets
    assert repeat_current(project, [[]], 1, template, control=SearchControl())[0] == pallets[:1]


def test_missing_kit_member_two_to_one_needs_last_bundle():
    project = example(kit=1, equal=True)
    project.pallet = PalletSettings(800, 300, 144, 314)
    project.order[0].per_kit = 2
    project.order[0].set_boxes(17)
    project.order[1].set_boxes(13)
    template = [Piece(400, 0, item=1)]
    (deck,), rest = repeat_layer(project, template, control=SearchControl())
    assert rest == [0, 1]
    assert [(p.item, p.short_boxes) for p in deck] == [(1, 0), (0, 0), (0, 7)]
    project.pallet.max_total_height_mm = 313
    assert repeat_layer(project, template, control=SearchControl()) == ([], [2, 2])
    project.pallet.max_total_height_mm = 314
    project.order[0].set_boxes(27)
    assert repeat_layer(project, template, control=SearchControl()) == ([], [3, 2])


def test_missing_short_kit_member_cannot_support_extra():
    project = example(kit=1, equal=True)
    project.pallet = PalletSettings(800, 300, 144, 444)
    project.order[1].set_boxes(3)
    project.order.append(OrderItem("В", 1, replace(project.order[0].bundle)))
    decks, rest = repeat_layer(project, [Piece(400, 0)], control=SearchControl())
    assert rest == [0, 0, 0]
    assert [[(p.item, p.short_boxes) for p in deck] for deck in decks] == [
        [(0, 7), (1, 3)], [(2, 0)]]


@pytest.mark.parametrize("mode, count", [("polygonal_stack", 1), ("polygonal", 2), ("dxf_bounds", 0)])
def test_missing_dxf_respects_mode_and_insets(tmp_path, mode, count):
    angle = profile(tmp_path/'angle', [(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)], 2)
    angle.bundle.mode = mode
    angle.kit = 1
    inset = OrderItem("Вставка", 2, BundleSettings("rectangular", 60, 60, 10, 10), kit=1)
    project = Project(pallet=PalletSettings(110, 120, 144, 344, -5, -10), order=[angle, inset])
    template = [Piece(45, 50, item=1)]
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert len(pallets) == count
    assert rest == ([0, 0] if count else [2, 2])
    for deck in pallets:
        assert not MixedLayer(project, deck).validate().errors
        assert {(p.x, p.y) for p in deck if p.item == 0} == {(5, 10)}


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("limit, expected", [(313, 2), (314, 1)])
def test_two_partial_kits_with_loose_stock(tmp_path, nested, limit, expected):
    rows = [OrderItem(str(i), 1, BundleSettings("rectangular", 100, 100, 10, 10), kit=k)
            for i, k in enumerate([1, 1, 2, 2, 0])]
    if nested:
        rows[0] = profile(tmp_path/'angle', [(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)])
        rows[0].kit = 1
        rows[0].bundle.boxes_per_bundle = rows[0].bundle.single_box_height_mm = 10
        rows[1].bundle = BundleSettings("rectangular", 60, 60, 10, 10)
    for row, boxes in zip(rows, [17, 13, 17, 14, 17]):
        row.set_boxes(boxes)
    project = Project(pallet=PalletSettings(400 if nested else 500, 100, 144, limit), order=rows)
    template = [Piece(0, 0), Piece(100, 0, item=2)]
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert rest == [0]*5
    assert len(pallets) == expected
    for n, deck in enumerate(pallets, 1):
        assert Counter(p.item for p in deck) == {i: 2//expected for i in range(5)}
        assert not MixedLayer(project, deck).validate().errors
        updated, _ = repeat_current(project, pallets, n, template, control=SearchControl())
        assert updated[n-1] == deck
        assert updated == pallets
    assert [s.boxes for s in mixed_pallets(project, pallets)] == ([78] if expected == 1 else [50, 28])


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("short, limit, count", [(True, 313, 2), (True, 314, 1),
                                                (False, 343, 2), (False, 344, 1)])
def test_partial_kits_with_different_ratios_and_heights(reverse, short, limit, count):
    rows = []
    for i, (unit, height, boxes) in enumerate([(1, 16, 10), (2, 10, 17), (1, 15, 10), (3, 6, 28)]):
        row = OrderItem(str(i), 1, BundleSettings("rectangular", 100, 100, height, 10),
                        kit=i//2+1, per_kit=unit)
        row.set_boxes(boxes if short else unit*10)
        rows.append(row)
    ids = [3, 2, 1, 0] if reverse else [0, 1, 2, 3]
    project = Project(pallet=PalletSettings(400, 100, 144, limit), order=[rows[i] for i in ids])
    template = [Piece(0, 0, item=ids[0]), Piece(100, 0, item=ids[2])]
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert rest == [0]*4 and len(pallets) == count
    sheets = list(mixed_pallets(project, pallets))
    assert sum(s.boxes for s in sheets) == (65 if short else 70)
    if count == 1:
        assert sheets[0].height_mm == limit
    for n, deck in enumerate(pallets, 1):
        amounts = Counter(p.item for p in deck)
        assert amounts[ids[1]] == 2*amounts[ids[0]]
        assert amounts[ids[3]] == 3*amounts[ids[2]]
        assert not MixedLayer(project, deck).validate().errors
        local = [piece for piece in template if amounts[piece.item]]
        assert repeat_current(project, pallets, n, local, control=SearchControl())[0] == pallets


@pytest.mark.parametrize("flipped", [False, True])
@pytest.mark.parametrize("half", [False, True])
@pytest.mark.parametrize("limit", [313, 314])
def test_rotated_kit_notches_roundtrip(tmp_path, flipped, half, limit):
    from dataclasses import asdict
    from storage.project_manager import load_project, save_project

    rows = []
    for kit, (leg, unit, height, boxes) in enumerate([(50, 2, 10, 17), (40, 3, 6, 28)], 1):
        angle = profile(tmp_path/str(kit), [(0, 0), (120, 0), (120, leg), (leg, leg),
                                           (leg, 100), (0, 100)])
        angle.kit = kit
        angle.per_kit = 1
        angle.bundle.boxes_per_bundle = 10
        angle.bundle.single_box_height_mm = 16
        angle.set_boxes(10)
        insert = OrderItem("Вставка", 1, BundleSettings("rectangular", 120-leg, 100-leg, height, 10),
                           kit=kit, per_kit=unit)
        insert.set_boxes(boxes)
        rows.extend([angle, insert])
    project = Project(pallet=PalletSettings(200, 120, 144, limit), order=rows)
    template = (Piece(0, 0, True, 2, half, flipped), Piece(100, 0, True, 0, not half, not flipped))
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert rest == [0]*4
    assert len(pallets) == (1 if limit == 314 else 2)
    project.results["mixed"] = seal(inputs(project, mixed=True), {
        "pallets": [[astuple(p) for p in deck] for deck in pallets], "contacts": [None]*len(pallets),
        "template": [asdict(piece) for piece in template], "number": 1})
    path = save_project(project, tmp_path/'saved')
    for folder in ('1', '2'):
        (tmp_path/folder).rename(tmp_path/('offline'+folder))
    restored, _ = load_project(path)
    decks, saved, *_ = read_mixed(restored)
    assert decks == pallets and saved == template
    for piece in saved:
        angle, = [p for deck in decks for p in deck if p.item == piece.item]
        assert angle == Placement(piece.item, piece.x_mm, piece.y_mm, 144, True,
                                  piece.half_turned, piece.flipped)
    assert sorted((p.item, p.short_boxes) for deck in decks for p in deck if p.short_boxes) == [(1, 7), (3, 8)]
    assert repeat_layer(restored, saved, control=SearchControl()) == (pallets, rest)
    for n, deck in enumerate(decks, 1):
        assert not MixedLayer(restored, deck).validate().errors
        counts = Counter(p.item for p in deck)
        assert counts[1] == counts[0]*2 and counts[3] == counts[2]*3
        local = [piece for piece in saved if counts[piece.item]]
        assert repeat_current(restored, decks, n, local, control=SearchControl())[0] == decks
    sheets = list(mixed_pallets(restored, decks))
    assert sum(s.boxes for s in sheets) == 65
    if limit == 314:
        assert sheets[0].height_mm == 314
