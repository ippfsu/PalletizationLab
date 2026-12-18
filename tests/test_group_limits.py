from dataclasses import replace

import pytest
from shapely import box

from gui.defaults import DefaultsDialog, factory, read_defaults
from main import MainWindow
from models.manual_layer import ManualLayer, ManualPlacement
from models.mixed_manual import MixedLayer, Piece
from models.project import BundleSettings, GroupLimits, OrderItem, PalletSettings, Project
from optimization.mixed import pack, repeat_current
from optimization.polygonal_stack import optimize_polygonal_stack
from optimization.rectangular import optimize_rectangular
from optimization.search_control import SearchControl
from optimization.truck import mixed_load
from reports.data import mixed_pallets
from reports.dimensions import measure
from reports.projections import TopView
from reports.steps import installation
from tests.test_defaults_export import app
from tests.test_manual_workspace import wait_for_calculation


@pytest.mark.parametrize("dxf", [False, True])
def test_axes_bound_to_deck_even_after_rotation(dxf):
    opts = dict(pallet_length_mm=1200, pallet_width_mm=800, base_height_mm=144,
                max_total_height_mm=544, bundle_height_mm=200, boxes_per_bundle=20,
                max_overhang_mm=20, width_overhang_mm=-10)
    if dxf:
        solve = optimize_polygonal_stack
        opts["geometry"] = box(0, 0, 390, 620)
    else:
        solve = optimize_rectangular
        opts.update(bundle_length_mm=390, bundle_width_mm=620)
    result = solve(**opts)[0]
    assert result.total_bundles == 8
    dx, dy = result.display_offset()
    for p in result.placements:
        assert p.rotated and p.x_mm+dx >= -20 and p.right+dx <= 1220
        assert p.y_mm+dy >= 10 and p.top+dy <= 790
    with pytest.raises(ValueError, match="Отступ"):
        solve(**dict(opts, width_overhang_mm=-400))


@pytest.mark.parametrize("auto", [False, True])
def test_group_geometry_and_reports(app, auto):
    bundle = BundleSettings("rectangular", 620, 390)
    project = Project(order=[OrderItem("А", 8, bundle), OrderItem("Б", 4, bundle, group=2)],
                      auto_quantity=auto,
                      group_limits={"1": GroupLimits(544, 20, -10), "2": GroupLimits(344, -10, 0)})
    pallets, _ = pack(project, control=SearchControl())
    assert [len(p) for p in pallets] == ([8, 3] if auto else [8, 3, 1])
    assert [mixed_load(project, p, control=SearchControl()).height_mm for p in pallets[:2]] == [544, 344]
    load = mixed_load(project, pallets[0], control=SearchControl())
    assert (load.length_mm, load.width_mm) == (1240, 800)
    data = list(mixed_pallets(project, pallets))
    for pallet, plan in zip(pallets, data):
        assert not MixedLayer(project, pallet).validate().errors
        assert installation(plan, project) == plan
    dims = measure(TopView(data[0]))
    assert dims.margins == (-20, -20, 10, 10)
    assert dims.allowance(0) == 20 and dims.allowance(3) == -10
    assert data[1].height_limit_mm == 344 and data[1].width_overhang_mm == 0
    invalid = replace(data[1].positions[0], z=344)
    with pytest.raises(ValueError, match="высоты"):
        installation(replace(data[1], positions=(invalid,)), project)


def test_manual_bounds_and_repetition():
    p = PalletSettings(1200, 800, 144, 544, 20, -10)
    bundle = BundleSettings("rectangular", 620, 390)
    single = ManualLayer(box(0, 0, 620, 390), p, bundle, [ManualPlacement(-20, 9)])
    assert "отступ" in single.warnings()
    project = Project(order=[OrderItem("А", 5, bundle)], group_limits={"1": p.limits()})
    result, _ = repeat_current(project, [[]], 1, [Piece(-20, 10)], control=SearchControl())
    assert [pos.z for pos in result[0]] == [144, 344]
    with pytest.raises(ValueError, match="отступ"):
        repeat_current(project, [[]], 1, [Piece(-20, 9)], control=SearchControl())


def test_import_move_edit_and_reopen(app, tmp_path, monkeypatch):
    window = MainWindow()
    p, m = window.pallet_page, window.mixed_page
    cell = m.table.cellWidget
    p.max_height.setValue(544)
    p.max_overhang.setValue(20)
    p.split_overhang.setChecked(True)
    assert p.width_overhang.value() == 20
    p.width_overhang.setValue(-10)
    p.add_to_mixed.click()
    p.add_to_mixed.click()
    p.max_height.setValue(744)
    p.add_to_mixed.click()
    p.width_overhang.setValue(0)
    p.add_to_mixed.click()
    assert [row.group for row in m.rows] == [1, 1, 2, 3]
    assert cell(0, 13).value() == 544 and cell(1, 15).value() == -10
    cell(1, 13).setValue(944)
    cell(0, 15).setValue(-12)
    assert cell(0, 13).value() == 944 and cell(1, 15).value() == -12
    cell(2, 9).setValue(1)
    assert cell(2, 13).value() == 944 and cell(2, 15).value() == -12
    cell(2, 9).setValue(7)
    assert cell(2, 15).value() == -12
    cell(1, 16).setChecked(False)
    cell(1, 14).setValue(5)
    assert not cell(0, 15).isEnabled() and cell(0, 15).value() == 5
    assert cell(2, 15).value() == -12
    p.split_overhang.setChecked(False)
    assert p.width_overhang.value() == 20
    p.split_overhang.setChecked(True)
    p.width_overhang.setValue(-7)
    window.calculate_pallet()
    wait_for_calculation(window)
    m.calculate()
    wait_for_calculation(window)
    window.calculate_truck()
    wait_for_calculation(window)
    path = tmp_path / "groups.json"
    window._save_to(path)
    monkeypatch.setattr("main.QFileDialog.getOpenFileName", lambda *args: (str(path), ""))
    other = MainWindow()
    other.open_project()
    wait_for_calculation(other)
    assert other.mixed_page.pallets == m.pallets and m.pallets
    assert other.project.group_limits == window.project.group_limits
    assert other.pallet_page.width_overhang.value() == -7
    assert other.truck_page.result == window.truck_page.result is not None
    other.close()
    original = window.box_template
    cell(0, 13).setValue(740)
    assert not m.pallets and window.truck_page.result is None
    assert window.box_template is original and original is not None and p.export_card.isEnabled()
    window.close()


def test_defaults_split(app):
    dialog = DefaultsDialog(factory())
    dialog.fields["pallet.max_overhang_mm"].setValue(20)
    dialog.separate.setChecked(True)
    dialog.fields["pallet.width_overhang_mm"].setValue(-10)
    dialog.accept()
    assert Project.from_dict(read_defaults()).pallet.limits() == GroupLimits(1800, 20, -10)
