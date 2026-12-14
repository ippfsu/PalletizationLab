from models.project import BundleSettings, OrderItem, PalletSettings, Project
from optimization.mixed import pack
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
