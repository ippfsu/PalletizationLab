from models.project import BundleSettings, OrderItem, PalletSettings, Project
from optimization.mixed import footprint_area, pack
from optimization.search_control import SearchControl
from storage.project_manager import load_project, save_project
from tests.test_dxf_importer import save_dxf
from visualization.pallet_scene import mixed_scene


def item(x, y, h, count):
    return OrderItem("Тип", count, BundleSettings("rectangular", x, y, h, 1))


def test_different_top_surfaces():
    project = Project(pallet=PalletSettings(200, 100, 10, 310),
                      order=[item(100, 100, 200, 1), item(100, 100, 100, 4)])
    pallets, rest = pack(project, control=SearchControl())
    assert len(pallets) == 1 and rest == [0, 0]
    scene = mixed_scene(project, pallets[0], control=SearchControl())
    assert scene.elevations == (10, 110, 210)
    assert scene.bundle_count == 5
    assert len({b.color for b in scene.batches}) == 2
    assert len({(pos.x, pos.z) for pos in pallets[0]}) == 5


def test_order_and_impossible_remainder():
    project = Project(pallet=PalletSettings(200, 100, 0, 100),
                      order=[item(100, 200, 100, 3), item(500, 300, 10, 4)])
    pallets, rest = pack(project, control=SearchControl())
    assert len(pallets) == 3 and rest == [0, 4]
    assert all(len(p) == 1 and p[0].rotated for p in pallets)


def test_free_quantity():
    project = Project(pallet=PalletSettings(300, 100, 0, 100), auto_quantity=True,
                      order=[item(200, 100, 100, 1), item(100, 100, 50, 1)])
    pallets, _ = pack(project, control=SearchControl())
    assert len(pallets) == 1 and len(pallets[0]) == 3


def test_multiple_dxf_same_name(tmp_path):
    project = Project()
    for x in (100, 200):
        folder = tmp_path / str(x)
        folder.mkdir()
        path = save_dxf(folder, lambda m: m.add_lwpolyline(
            [(0, 0), (x, 0), (x, 80), (0, 80)], close=True))
        row = item(x, 80, 100, 1)
        row.bundle.mode = "dxf_bounds"
        row.bundle.dxf_source = str(path)
        project.order.append(row)
    saved, _ = load_project(save_project(project, tmp_path / "out"))
    assert len({r.bundle.dxf_source for r in saved.order}) == 2
    pallets, _ = pack(saved, control=SearchControl())
    scene = mixed_scene(saved, pallets[0], control=SearchControl())
    assert len(scene.batches) == 2 and all(b.mesh for b in scene.batches)
    assert Project.from_dict({}).order == []


def test_bridge_across_equal_tops():
    project = Project(pallet=PalletSettings(200, 100, 10, 140),
                      order=[item(100, 100, 100, 2), item(200, 100, 30, 1)])
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1
    assert [(p.item, p.z) for p in pallets[0]] == [(0, 10), (0, 10), (1, 110)]


def test_free_quantity_prefers_filled_volume():
    project = Project(pallet=PalletSettings(200, 100, 0, 100), auto_quantity=True,
                      order=[item(120, 100, 100, 1), item(100, 100, 100, 1)])
    pallets, _ = pack(project, control=SearchControl())
    assert [p.item for p in pallets[0]] == [1, 1]


def test_decimal_grid_and_overhang():
    project = Project(pallet=PalletSettings(300.1, 100, 0, 100, 0.1),
                      order=[item(100.1, 100.2, 100, 3)])
    pallets, rest = pack(project, control=SearchControl())
    assert len(pallets) == 1 and rest == [0]
    assert max(p.x for p in pallets[0]) == 200.1


def test_cancel_during_packing():
    import pytest
    from optimization.search_control import SearchStopped

    control = SearchControl(on_progress=lambda *_: control.cancel())
    with pytest.raises(SearchStopped):
        pack(Project(order=[item(10, 10, 10, 10000)]), control=control)


def test_support_keeps_gaps_and_steps():
    from optimization.mixed import _surfaces

    control = SearchControl()
    for vertical in (False, True):
        for tops in ([(0, 0, 99, 100), (100, 0, 100, 100)],
                     [(0, 0, 100, 100), (100, 0, 100, 99)]):
            assert sorted(_surfaces(tops, vertical, control)) == tops
        tiles = [(x, y, 100, 100) for x in (0, 100) for y in (0, 100)]
        assert _surfaces(tiles, vertical, control) == [(0, 0, 200, 200)]


def test_large_mixed_order():
    project = Project(pallet=PalletSettings(1200, 800, 0, 1600),
                      order=[item(100, 100, 10, 12800), item(200, 100, 4, 1280)])
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0, 0] and len(pallets) == 1
    assert len(pallets[0]) == 14080


def test_alternate_cut_saves_a_pallet():
    project = Project(pallet=PalletSettings(600, 500, 0, 100),
                      order=[item(400, 200, 100, 1), item(500, 100, 100, 2)])
    pallets, rest = pack(project, control=SearchControl())
    assert len(pallets) == 1 and rest == [0, 0]
    assert sum(p.rotated for p in pallets[0]) == 3
    assert footprint_area(project, pallets, SearchControl()) == 400 * 500


def test_single_item_group_prefers_tighter_layout():
    for auto in (False, True):
        project = Project(pallet=PalletSettings(1200, 800, 144, 344), auto_quantity=auto,
                          order=[item(250, 150, 200, 24)])
        pallets, _ = pack(project, control=SearchControl())
        assert list(map(len, pallets)) == [24]
        assert footprint_area(project, pallets, SearchControl()) == 1200 * 750


def test_manual_mixed_dxf_hole_and_height(tmp_path):
    from models.mixed_manual import MixedLayer, Piece

    def rings(m):
        for a, b in [(0, 200), (50, 150)]:
            m.add_lwpolyline([(a, a), (b, a), (b, b), (a, b)], close=True)

    row = item(200, 200, 150, 1)
    row.bundle.mode = "dxf_bounds"
    row.bundle.dxf_source = str(save_dxf(tmp_path, rings))
    project = Project(pallet=PalletSettings(300, 300, 0, 160),
                      order=[row, item(80, 80, 100, 2)])
    layer = MixedLayer(project, [])
    layer.placements.append(Piece(0, 0))
    layer.z = 80
    layer.placements.append(Piece(60, 60, item=1))
    assert "Пересечение" not in layer.warnings()
    assert "отверстия" in layer.warnings()
    assert "высоты" in layer.warnings()
    layer.placements.append(Piece(0, 0, item=1))
    assert "пересекаются" in layer.warnings()


def test_lower_edit_warns_about_unsupported_upper_piece():
    from models.mixed_manual import MixedLayer, Piece

    project = Project(pallet=PalletSettings(200, 100, 0, 130),
                      order=[item(100, 100, 100, 2), item(200, 100, 30, 1)])
    pallets, _ = pack(project, control=SearchControl())
    layer = MixedLayer(project, pallets[0])
    assert not layer.warnings()
    layer.placements.clear()
    assert "опора (Z=100" in layer.warnings()
    layer.placements.extend([Piece(0, 0), Piece(100, 0)])
    assert not layer.warnings()


def test_muted_palette_matches_scene():
    from colorsys import rgb_to_hsv
    from visualization.pallet_scene import mixed_color

    colors = [mixed_color(i) for i in range(16)]
    assert len(set(colors)) == len(colors)
    for color in colors:
        rgb = bytes.fromhex(color[1:])
        assert rgb_to_hsv(*rgb)[1] < 0.4
    project = Project(order=[item(100, 100, 100, 1)])
    pallets, _ = pack(project, control=SearchControl())
    assert mixed_scene(project, pallets[0], control=SearchControl()).batches[0].color == colors[0]


def test_repeat_layer_mixed_heights_and_exact_quantities():
    from models.mixed_manual import Piece
    from optimization.mixed import repeat_layer

    project = Project(pallet=PalletSettings(200, 100, 10, 310),
                      order=[item(100, 100, 150, 3), item(50, 100, 100, 8),
                             item(80, 80, 50, 2)])
    template = [Piece(0, 0), Piece(100, 0, True, 1)]
    pallets, rest = repeat_layer(project, template, control=SearchControl())
    assert rest == [0, 0, 0]
    assert [len(p) for p in pallets] == [5, 6, 2]
    assert [p.z for p in pallets[1] if p.item == 2] == [160, 210]
    assert [p.z for p in pallets[0] if p.item == 0] == [10, 160]
    assert [p.z for p in pallets[0] if p.item == 1] == [10, 110, 210]
    assert all(p.rotated and p.x == 100 for pallet in pallets for p in pallet if p.item == 1)
    project.auto_quantity = True
    auto, _ = repeat_layer(project, template, control=SearchControl())
    assert auto == pallets[:1]


def test_order_independent_equal_volume():
    from itertools import permutations

    layouts = set()
    for rows in permutations([(2, 4, 3, 2), (2, 6, 2, 3), (4, 6, 1, 8)]):
        project = Project(pallet=PalletSettings(9, 8, 0, 10), order=[item(*r) for r in rows])
        pallets, rest = pack(project, control=SearchControl())
        assert len(pallets) == 1 and not any(rest)
        layouts.add(tuple((rows[p.item], p.x, p.y, p.z, p.rotated) for p in pallets[0]))
    assert len(layouts) == 1


def test_separate_groups_and_local_kits():
    from models.kits import requirements
    from models.mixed_manual import Piece
    import pytest

    project = Project(pallet=PalletSettings(200, 100, 0, 100),
                      order=[item(100, 100, 100, 1) for _ in range(3)])
    for row in project.order:
        row.kit = 1
    project.order[0].group = 3
    assert len(requirements(project)) == 2
    for auto in (False, True):
        project.auto_quantity = auto
        pallets, _ = pack(project, control=SearchControl())
        assert [{p.item for p in pallet} for pallet in pallets] == [{1, 2}, {0}]
    with pytest.raises(ValueError, match="групп"):
        pack(project, control=SearchControl(), template=[Piece(0, 0, item=i) for i in range(2)])


def test_group_and_short_bundle_json():
    project = Project(order=[OrderItem("A", 1, BundleSettings(), group=4)])
    project.order[0].set_boxes(23)
    data = project.to_dict()
    assert Project.from_dict(data).order == project.order
    del data["order"][0]["group"], data["order"][0]["box_quantity"]
    row = Project.from_dict(data).order[0]
    assert row.group == 1 and row.boxes_for(row.quantity) == 40


def test_one_rectangular_position_matches_single_preview():
    from optimization.rectangular import optimize_rectangular
    from visualization.box_order import trim_scene
    from visualization.pallet_scene import prepare_pallet_scene

    row = OrderItem("Пачка 4", 1, BundleSettings("rectangular", 423, 287, 10, 20))
    row.set_boxes(2041)
    project = Project(pallet=PalletSettings(1200, 800, 144, 1800), order=[row])
    project.optimization.layer_mode = "bond"
    variant = optimize_rectangular(
        pallet_length_mm=1200, pallet_width_mm=800, base_height_mm=144,
        max_total_height_mm=1800, bundle_length_mm=423, bundle_width_mm=287,
        bundle_height_mm=200, boxes_per_bundle=20, layer_mode="bond")[0]
    scene = prepare_pallet_scene(variant, control=SearchControl())
    pallets, rest = pack(project, control=SearchControl())
    assert rest == [0] and list(map(len, pallets)) == [48, 48, 7]
    for pallet, boxes in zip(pallets, (960, 960, 121)):
        preview = trim_scene(scene, boxes, 20)
        expected = sorted((*origin, *batch.size) for batch in preview.batches for origin in batch.origins)
        actual = sorted((p.x, p.y, p.z, *((287, 423) if p.rotated else (423, 287)),
                         row.bundle.height_for(p.short_boxes)) for p in pallet)
        assert actual == expected


def test_vertical_compact_order_with_overhang():
    from collections import Counter
    from optimization.bonding import vertical
    from reports.data import mixed_pallets
    from reports.steps import installation

    for count in (1, 2):
        rows = [OrderItem(f"Пачка {i+1}", 40, BundleSettings("rectangular", 286, 253, 10, 20))
                for i in range(count)]
        for row in rows:
            row.set_boxes(800)
        project = Project(pallet=PalletSettings(1200, 800, 144, 1800, 100), order=rows)
        project.optimization.layer_mode = "vertical"
        project.optimization.minimum_support_percent = 100
        pallets, rest = pack(project, control=SearchControl())
        assert rest == [0] * count
        pallet, = pallets
        assert Counter(p.item for p in pallet) == {i: 40 for i in range(count)}
        assert vertical(project, pallet)
        data, = mixed_pallets(project, pallets)
        assert installation(data, project).boxes == count * 800
        if count == 1:
            assert footprint_area(project, pallets, SearchControl()) == 1265 * 858
            assert data.height_mm == 744
        else:
            assert all(0 <= p.x <= 1200 - (253 if p.rotated else 286)
                       and 0 <= p.y <= 800 - (286 if p.rotated else 253) for p in pallet)
