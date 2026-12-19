import pytest
from PySide6.QtCore import QRectF
from shapely import box

from gui import defaults
from gui.manual_layer_dialog import ManualLayerDialog
from gui.mixed_manual import MixedDialog
from main import MainWindow
from models.manual_layer import ManualLayer, ManualPlacement
from models.project import BundleSettings, OrderItem, Project
from optimization.mixed import Placement
from optimization.search_control import SearchControl
from reports.data import mixed_pallets
from reports.projections import TopView
from tests.test_defaults_export import app
from tests.test_dxf_importer import save_dxf
from visualization.box_order import trim_scene
from visualization.pallet_scene import mixed_scene, prepare_pallet_scene
from visualization.strap import bundle_meshes, straps_visible
from visualization.wooden_pallet import wooden_pallet


@pytest.mark.parametrize("size, bounds", [
    ((400, 300, 200), (194, 206, 0, 300, 0, 200)),
    ((300, 400, 70), (0, 300, 194, 206, 0, 70)),
    ((50, 50, 20), (23, 27, 0, 50, 0, 20)),
])
def test_strap_follows_short_side_inside_original_box(size, bounds):
    import pyvista as pv
    body, strap = bundle_meshes(pv, size)
    plain, hidden = bundle_meshes(pv, size, show_strap=False)
    assert hidden is None
    assert tuple(body.bounds) == tuple(plain.bounds) == (0, size[0], 0, size[1], 0, size[2])
    assert tuple(strap.bounds) == pytest.approx(bounds)
    assert body.volume + strap.volume == pytest.approx(plain.volume)


def test_timber_envelope_and_fork_openings():
    import pyvista as pv
    mesh = wooden_pallet(pv, 1000, 900, 120)
    assert tuple(mesh.bounds) == pytest.approx((0, 1000, 0, 900, 0, 120))
    assert mesh.n_open_edges == 0
    assert len(set(mesh.connectivity()["RegionId"])) == 20
    # Openings between blocks admit forks from either side.
    for x in (270, 730):
        assert not len(mesh.ray_trace((x, -10, 60), (x, 910, 60))[0])
    for y in (240, 660):
        assert not len(mesh.ray_trace((-10, y, 60), (1010, y, 60))[0])
    assert len(mesh.ray_trace((500, -10, 60), (500, 910, 60))[0]) == 6


def test_rectangular_dxf_stays_unstrapped_in_mixed_views(app, tmp_path):
    path = save_dxf(tmp_path, lambda m: m.add_lwpolyline(
        [(0, 0), (400, 0), (400, 300), (0, 300)], close=True))
    dxf = BundleSettings("dxf_bounds", 400, 300, dxf_source=str(path))
    project = Project(order=[OrderItem("Пачка", 2, BundleSettings()), OrderItem("DXF", 1, dxf)])
    positions = [Placement(0, 0, 0, 144, False), Placement(0, 400, 0, 144, True),
                 Placement(1, 700, 0, 144, False)]
    scene = mixed_scene(project, positions, control=SearchControl())
    assert [b.size for b in scene.batches] == [(400, 300, 200), (300, 400, 200), None]
    assert scene.batches[-1].mesh is not None
    view = TopView(next(mixed_pallets(project, [positions])))
    assert view.straps == {(0, 0, False): QRectF(194, -300, 12, 300),
                           (0, 90, False): QRectF(0, -206, 300, 12)}
    dialog = MixedDialog(project, positions)
    assert dialog.items_by_index[0].brush().gradient() is not None
    assert dialog.items_by_index[2].brush().gradient() is None
    dialog.close()


def test_manual_rotation_and_partial_bundle(app):
    project = Project()
    layer = ManualLayer(box(0, 0, 400, 300), project.pallet, project.bundle,
                        [ManualPlacement(300, 150)])
    layer.rectangular = True
    dialog = ManualLayerDialog(layer)
    dialog.select_all()
    brush = dialog.items_by_index[0].brush()
    assert brush.gradient().finalStop().x() > brush.gradient().start().x()
    dialog.rotate()
    brush = dialog.items_by_index[0].brush()
    assert brush.gradient().finalStop().y() > brush.gradient().start().y()
    scene = prepare_pallet_scene(layer, geometry=layer.geometry, manual=True, control=SearchControl())
    assert trim_scene(scene, 7, 20).batches[0].size == (300, 400, 70)
    dialog.close()


def test_strap_preference_updates_open_views_and_persists(app, monkeypatch):
    window = MainWindow()
    original = window.project.to_dict()
    refreshed = []
    for view in (window.pallet_page.viewport, window.mixed_page.view):
        monkeypatch.setattr(view, "refresh_straps", lambda v=view: refreshed.append(v))

    def toggle(dialog):
        field = dialog.fields["show_strap"]
        field.setChecked(not field.isChecked())
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(defaults.DefaultsDialog, "exec", toggle)
    assert straps_visible() and defaults.factory()["show_strap"]
    window.defaults_action.trigger()
    try:
        assert refreshed == [window.pallet_page.viewport, window.mixed_page.view]
        assert not straps_visible() and not defaults.read_defaults()["show_strap"]
        assert window.project.to_dict() == original
        project = Project(order=[OrderItem("Пачка", 1, BundleSettings())])
        data = next(mixed_pallets(project, [[Placement(0, 0, 0, 144, False)]]))
        assert not TopView(data).straps
        dialog = MixedDialog(project, [Placement(0, 0, 0, 144, False)])
        assert dialog.items_by_index[0].brush().gradient() is None
        dialog.close()
        window.defaults_action.trigger()
        assert straps_visible() and TopView(data).straps
    finally:
        app.setProperty("show_strap", True)
        window.close()
