from pathlib import Path
import sys

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QProgressDialog

from gui import defaults
from gui.truck_export import export_report, production_card
from main import MainWindow
from optimization.mixed import Placement
from optimization.truck import LoadedPallet, TruckLayout, optimize_truck
from tests.test_manual_workspace import wait_for_calculation
from visualization.truck_report import compose_report, group_pallets, save_report


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    monkeypatch.setattr(defaults, "settings",
                        lambda: QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    return QApplication.instance() or QApplication([])


def test_defaults_restart_new_project_and_reset(app, monkeypatch):
    window = MainWindow()
    original = window.project.project_id

    def change(dialog):
        dialog.fields["name"].setText("Смена")
        dialog.fields["pallet.length_mm"].setValue(1260)
        dialog.fields["bundle.boxes_per_bundle"].setValue(14)
        dialog.fields["optimization.objective"].setCurrentIndex(1)
        dialog.fields["optimization.time_limit_seconds"].setValue(25)
        dialog.fields["truck.width_mm"].setValue(2300)
        dialog.fields["truck.gap_mm"].setValue(12.5)
        dialog.fields["mixed.quantity"].setValue(7)
        dialog.fields["auto_quantity"].setChecked(True)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(defaults.DefaultsDialog, "exec", change)
    window.defaults_action.trigger()
    assert window.pallet_page.pallet_length.value() == 1200
    assert window.project.project_id == original
    monkeypatch.setattr("main.QInputDialog.getText", lambda *a, **kw: ("Новый", True))
    window.new_project()
    assert window.project.name == "Новый" and window.project.project_id != original
    assert window.pallet_page.pallet_length.value() == 1260
    assert window.pallet_page.pallet_preset.currentIndex() == 2
    window.close()
    other = MainWindow()
    assert other.project.name == "Смена"
    assert other.pallet_page.boxes_count.value() == 14
    assert other.pallet_page.objective.currentData() == "max_density"
    assert other.pallet_page.time_limit.value() == 25
    assert other.truck_page.width.value() == 2300
    assert other.truck_page.gap.value() == 12.5
    assert other.mixed_page.auto.isChecked()
    other.mixed_page.add()
    assert other.project.order[0].quantity == 7
    dialog = defaults.DefaultsDialog(other.defaults)
    dialog.populate(defaults.factory())
    dialog.reject()
    assert defaults.read_defaults()["name"] == "Смена"
    dialog.accept()
    assert defaults.read_defaults() == defaults.factory()
    other.close()


def test_defaults_dxf(app):
    dialog = defaults.DefaultsDialog(defaults.factory())
    dialog.fields["bundle.mode"].setCurrentIndex(1)
    dialog.set_dxf(str(Path(__file__).parent / "fixtures" / "l_shape.dxf"), 0)
    dialog.accept()
    window = MainWindow()
    assert window.pallet_page.dxf_geometry is not None
    assert window.pallet_page.bundle_mode.currentData() == "dxf_bounds"
    window.close()


def test_loaded_types_ignore_order_and_exclude_unloaded(app, tmp_path):
    a = Placement(0, 0, 0, 100, False)
    b = Placement(1, 200, 0, 100, True)
    c = Placement(1, 200, 0, 100, False)
    pallets = [[a, b], [c], [b, a], [a, c]]
    load = LoadedPallet(1200, 800, 900, 20)
    layout = optimize_truck(length_mm=3600, width_mm=800, height_mm=2000, count=3, pallet=load)
    result = TruckLayout(layout.placements, 1, 60, layout.area_mm2, 100, numbers=(4, 3, 1))
    labels, sources = group_pallets(result, pallets)
    assert labels == [0, 1, 1] and sources == [3, 2]
    calls = []

    def picture(i):
        calls.append(i)
        img = QImage(240, 160, QImage.Format_RGB32)
        img.fill(0xffcc0000)
        return img

    image = compose_report("Проверка", (3600, 800, 2000), result, labels, [load, load], picture)
    assert calls == [0, 1]
    path = tmp_path / "Загрузка.png"
    save_report(image, path)
    assert QImage(str(path)).size() == image.size()
    assert group_pallets(layout) == ([0, 0, 0], [0])


def test_truck_export_after_calculation_and_reset(app, monkeypatch, tmp_path):
    window = MainWindow()
    truck = window.truck_page
    assert not truck.export.isEnabled()
    window.calculate_pallet()
    wait_for_calculation(window)
    truck.calculate.click()
    wait_for_calculation(window)
    assert truck.export.isEnabled() and truck.export_card.isEnabled()
    monkeypatch.setattr("gui.pallet_export.QFileDialog.getExistingDirectory", lambda *args: str(tmp_path))
    monkeypatch.setattr("gui.pallet_export.QMessageBox.warning", lambda *args: pytest.fail(str(args)))
    truck.export_card.trigger()
    saved, = tmp_path.glob("*/*.png")
    assert QImage(str(saved)).width() == 3508
    assert "Осталось" not in production_card(window).project
    scenes = []

    def picture(plotter, scene):
        scenes.append(scene)
        img = QImage(80, 60, QImage.Format_RGB32)
        img.fill(0xff00cc00)
        return img

    class Plotter:
        def __init__(self, **kwargs):
            pass

        def close(self):
            pass

    monkeypatch.setattr("pyvista.Plotter", Plotter)
    monkeypatch.setattr("gui.truck_export.render_pallet", picture)
    path = tmp_path / "truck.png"
    export_report(window, path, QProgressDialog())
    assert path.is_file() and len(scenes) == 1
    assert scenes[0].bundle_count == 64
    assert truck.export in window.png_menu.actions()
    assert truck.export_card in window.png_menu.actions()
    window.tabs.setCurrentWidget(truck)
    window.show()
    app.processEvents()
    assert truck.plan.has_report
    preview = truck.plan.scene().items()[-1].pixmap().toImage()
    assert preview == QImage(str(path)).convertToFormat(preview.format())
    assert any("Паллета 1" in item.toolTip() for item in truck.plan.scene().items())
    called = []
    monkeypatch.setattr("gui.truck_export.export_dialog", called.append)
    truck.export.trigger()
    assert called == [window]
    truck.height.setValue(100)
    assert not truck.export.isEnabled() and not truck.export_card.isEnabled() and truck.result is None
    assert not truck.plan.has_report
    window.close()


def test_mixed_report_uses_actual_loaded_numbers(app, monkeypatch, tmp_path):
    window = MainWindow()
    page = window.mixed_page
    page.add()
    page.table.cellWidget(0, 3).setValue(129)
    page.calculate()
    wait_for_calculation(window)
    truck = window.truck_page
    truck.height.setValue(400)
    truck.calculate.click()
    wait_for_calculation(window)
    assert truck.result.numbers == (3,)
    card = production_card(window)
    assert card.pages[0].rows[0].cells[1] == "Сборная № 3"
    assert f"На оставшихся паллетах коробок   {sum(p.boxes for p in truck.order_loads[:2])}" in card.project
    assert not card.image(0).isNull()
    captured = []

    def picture(plotter, scene):
        captured.append(scene.bundle_count)
        image = QImage(32, 32, QImage.Format_RGB32)
        image.fill(0xff889900)
        return image

    from unittest.mock import MagicMock
    monkeypatch.setattr("pyvista.Plotter", MagicMock())
    monkeypatch.setattr("gui.truck_export.render_pallet", picture)
    export_report(window, tmp_path / "mixed.png", QProgressDialog())
    assert captured == [1]
    assert page.selector.value() == 1
    window.close()


def test_quantity_controls_preview_truck_and_export(app, monkeypatch, tmp_path):
    window = MainWindow()
    page, truck = window.pallet_page, window.truck_page
    page.box_quantity.setValue(1287)
    window.calculate_pallet()
    wait_for_calculation(window)
    assert not truck.pallet_count.isVisibleTo(truck)
    assert page.order_selector.count() == 2
    page.order_selector.setCurrentIndex(1)
    scene = page.viewport.full_scene
    assert scene.bundle_count == 1 and scene.batches[0].size[2] == 70
    assert page.results_table.item(3, 1).text() == "7"
    truck.calculate.click()
    wait_for_calculation(window)
    assert truck.result.boxes == 1287 and len(truck.result.placements) == 2
    rows = production_card(window).pages[0].rows
    assert [r.cells[1] for r in rows] == ["Полная", "Неполная", "Итого"]
    assert [r.cells[-1] for r in rows] == ["1280", "7", "1287"]
    captured = []

    def picture(plotter, scene):
        captured.append(scene.bundle_count)
        return QImage(32, 32, QImage.Format_RGB32)

    from unittest.mock import MagicMock
    monkeypatch.setattr("pyvista.Plotter", MagicMock())
    monkeypatch.setattr("gui.truck_export.render_pallet", picture)
    export_report(window, tmp_path / "order.png", QProgressDialog())
    assert captured == [64, 1]
    assert page.viewport.full_scene is scene
    truck.length.setValue(1200)
    truck.width.setValue(800)
    truck.calculate.click()
    wait_for_calculation(window)
    assert truck.result.boxes == 1280 and "Осталось коробок: 7" in truck.summary.text()
    assert "Осталось паллет: 1 · коробок: 7" in truck.load_warning.text()
    assert not truck.load_warning.isHidden()
    page.box_quantity.setValue(0)
    assert truck.result is None
    truck.length.setValue(48000)
    truck.calculate.click()
    wait_for_calculation(window)
    assert len(truck.result.placements) == 40
    assert truck.result.boxes == 51200
    assert truck.load_warning.isHidden()
    window.close()


def test_add_from_pallet_and_short_bundle_on_second_pallet(app):
    window = MainWindow()
    source, page = window.pallet_page, window.mixed_page
    source.box_quantity.setValue(1287)
    source.add_to_mixed.click()
    source.box_quantity.setValue(0)
    source.add_to_mixed.click()
    assert window.tabs.currentWidget() is source
    assert [r.quantity for r in page.rows] == [65, 1]
    page.table.cellWidget(1, 9).setValue(2)
    page.calculate()
    wait_for_calculation(window)
    loads = window.truck_page.order_loads
    assert [p.boxes for p in loads] == [1280, 7, 20]
    assert (loads[1].height_mm, loads[2].height_mm) == (214, 344)
    assert page.table.item(0, 11).text() == "1287"
    window.truck_page.calculate.click()
    wait_for_calculation(window)
    assert window.truck_page.result.boxes == 1307
    page.table.cellWidget(0, 3).setValue(2)
    assert page.table.item(0, 10).text() == "40"
    assert not window.truck_page.order_loads
    window.close()


@pytest.mark.parametrize("can_reverse", [True, False])
def test_mixed_contact_warning(app, tmp_path, can_reverse, monkeypatch):
    from unittest.mock import Mock
    from geometry import dxf_importer

    read = Mock(wraps=dxf_importer.ezdxf.readfile)
    monkeypatch.setattr(dxf_importer.ezdxf, "readfile", read)
    from tests.test_dxf_importer import save_dxf
    from tests.test_mixed import item

    window = MainWindow()
    page = window.mixed_page
    base = item(200, 100, 100, 1)
    base.kit = 1
    base.bundle.mode = "dxf_bounds"
    base.bundle.dxf_source = str(save_dxf(tmp_path, lambda m: m.add_lwpolyline(
        [(0, 0), (200, 0), (200, 100), (75, 100), (75, 50), (0, 50)], close=True)))
    upper = item(200, 100, 100, 1)
    if not can_reverse:
        # A central notch cannot cover or align with the corner notch in any orientation.
        folder = tmp_path / "notch"
        folder.mkdir()
        upper.bundle.mode = "dxf_bounds"
        upper.bundle.dxf_source = str(save_dxf(folder, lambda m: m.add_lwpolyline(
            [(0, 0), (200, 0), (200, 100), (125, 100), (125, 60), (75, 60),
             (75, 100), (0, 100)], close=True)))
    page.rows.extend([base, upper])
    page.refresh()
    window.pallet_page.pallet_length.setValue(200)
    window.pallet_page.pallet_width.setValue(100)
    page.calculate()
    wait_for_calculation(window)
    assert len(page.pallets) == 1
    assert read.call_count == (1 if can_reverse else 2)
    if can_reverse:
        assert "100.00 %" in page.info.text()
        assert "Опора ниже" not in page.info.text()
    else:
        assert "Опора ниже 95 % на паллетах № 1" in page.info.text()
    window.close()


@pytest.mark.parametrize("mixed_source", [True, False])
def test_reopen_both_layouts_and_export_without_search(app, tmp_path, monkeypatch, mixed_source):
    from copy import deepcopy
    from unittest.mock import MagicMock
    from models.mixed_manual import Piece

    window = MainWindow()
    page, mixed = window.pallet_page, window.mixed_page
    page.box_quantity.setValue(1287)
    page.add_to_mixed.click()
    mixed.calculate()
    wait_for_calculation(window)
    pallets = deepcopy(mixed.pallets)
    pallets[1] = [Placement(0, 77.5, 120, 144, True, True, False)]
    template = (Piece(77.5, 120, True, 0, True, False),)
    mixed.run_layout(deepcopy(window.project), None, pallets, 2, template=template)
    wait_for_calculation(window)
    mixed.view.layer_selector.setValue(1)
    window.calculate_pallet()
    wait_for_calculation(window)
    page.order_selector.setCurrentIndex(1)
    if mixed_source:
        window.truck_page.set_mixed_loads(mixed.loads, False)
    window.calculate_truck()
    wait_for_calculation(window)
    expected = window.truck_page.result
    assert expected.boxes == 1287
    window.tabs.setCurrentIndex(2)
    path = tmp_path / "order.json"
    window._save_to(path)
    contacts = mixed.contacts
    window.close()

    def forbidden(*args, **kwargs):
        pytest.fail("Повторная оптимизация")

    for name in ("main.optimize_rectangular", "gui.mixed.pack", "gui.mixed.repeat_layer",
                 "main.load_boxes", "main.optimize_order_truck", "main.optimize_truck"):
        monkeypatch.setattr(name, forbidden)
    monkeypatch.setattr("main.QFileDialog.getOpenFileName", lambda *args: (str(path), ""))
    other = MainWindow()
    other.open_project()
    wait_for_calculation(other)
    restored = other.mixed_page
    assert restored.pallets == [pallets[0], [Placement(0, 77.5, 120, 144, True, True, False, 7)]]
    assert restored.view.full_scene.batches[0].size[-1] == 70
    assert restored.contacts == contacts and restored.template == template
    assert restored.selector.value() == 2 and restored.view.layer_selector.value() == 1
    assert restored.table.item(0, 11).text() == "1287"
    assert "смещение центра объёма" in restored.info.text()
    assert "перепад стопок 0.0 мм" in restored.info.text()
    assert restored.measurements == mixed.measurements
    assert other.pallet_page.order_selector.currentIndex() == 1
    assert other.pallet_page.viewport.full_scene.batches[0].size[-1] == 70
    assert other.tabs.currentIndex() == 2
    assert other.truck_page.mixed_source == mixed_source
    assert other.truck_page.result == expected
    assert other.truck_page.export.isEnabled()
    monkeypatch.setattr("pyvista.Plotter", MagicMock())
    monkeypatch.setattr("gui.truck_export.render_pallet",
                        lambda *args: QImage(32, 32, QImage.Format_RGB32))
    from gui.pallet_export import selected_mixed_card
    monkeypatch.setattr("gui.pallet_export.render_pallet",
                        lambda *args: QImage(32, 32, QImage.Format_RGB32))
    assert restored.export_card.isEnabled() and restored.export_steps.isEnabled()
    card = selected_mixed_card(restored)
    assert "№ 2" in card.title and card.pages[0].rows[-1].cells[-2:] == ("1", "7")
    assert "неполная" in card.pages[0].rows[0].cells[1]
    assert "П —" not in card.footer
    export_report(other, tmp_path / "report.png", QProgressDialog())
    assert not QImage(str(tmp_path / "report.png")).isNull()
    other.pallet_page.pallet_length.setValue(1100)
    assert not restored.pallets and not other.truck_page.export.isEnabled()
    other.save_project()
    other.open_project()
    wait_for_calculation(other)
    assert not other.pallet_variants and not other.mixed_page.pallets
    assert other.truck_page.result is None
    other.close()


def test_mixed_geometry_inherited_editable_and_saved(app, tmp_path):
    from geometry.dxf_importer import import_dxf
    from storage.project_manager import load_project

    window = MainWindow()
    source, mixed = window.pallet_page, window.mixed_page
    path = Path(__file__).parent / "fixtures" / "l_shape.dxf"
    source.set_dxf_geometry(path, import_dxf(path).candidates[0])
    source.bundle_mode.setCurrentIndex(source.bundle_mode.findData("polygonal"))
    source.add_to_mixed.click()
    mixed.add()
    first, second = (mixed.table.cellWidget(i, 12) for i in range(2))
    assert first.currentData() == second.currentData() == "polygonal"
    assert mixed.table.visualColumn(12) == 1
    mixed.calculate()
    wait_for_calculation(window)
    assert mixed.pallets
    first.setCurrentIndex(first.findData("dxf_bounds"))
    assert not mixed.pallets and not window.truck_page.calculate.isEnabled()
    assert second.currentData() == source.bundle_mode.currentData() == "polygonal"
    second.setCurrentIndex(second.findData("polygonal_stack"))
    window._save_to(tmp_path / "geometry.json")
    saved, _ = load_project(tmp_path / "geometry.json")
    assert [row.bundle.mode for row in saved.order] == ["dxf_bounds", "polygonal_stack"]
    window.close()


def test_mixed_ranges_preserve_individual_pallets_and_short_bundle(app):
    from copy import deepcopy
    from dataclasses import replace

    window = MainWindow()
    window.pallet_page.box_quantity.setValue(9*1280 - 1)
    page = window.mixed_page
    page.add()
    page.calculate()
    wait_for_calculation(window)
    assert [page.ranges.itemText(i) for i in range(2)] == ["Паллета 1–8", "Паллета 9"]
    assert len(window.truck_page.order_loads) == 9
    page.ranges.setCurrentIndex(1)
    wait_for_calculation(window)
    assert page.shown == 9 and page.loads[8].boxes == 1279
    page.ranges.setCurrentIndex(0)
    wait_for_calculation(window)
    page.selector.setValue(4)
    wait_for_calculation(window)
    assert page.shown == 4 and page.ranges.currentIndex() == 0
    pallets = deepcopy(page.pallets)
    pallets[3][0] = replace(pallets[3][0], flipped=True)
    page.run_layout(deepcopy(window.project), None, pallets, 4)
    wait_for_calculation(window)
    assert [page.ranges.itemText(i) for i in range(4)] == [
        "Паллета 1–3", "Паллета 4", "Паллета 5–8", "Паллета 9"]
    assert page.shown == 4 and page.ranges.currentIndex() == 1
    window.close()


def test_layer_controls_tooltips_defaults_and_project(app):
    from PySide6.QtCore import Qt
    from models.project import Project

    dialog = defaults.DefaultsDialog(defaults.factory())
    modes = dialog.fields["optimization.layer_mode"]
    loss = dialog.fields["optimization.allow_capacity_loss"]
    assert modes.currentData() == "auto" and not loss.isChecked()
    modes.setCurrentIndex(1)
    loss.setChecked(True)
    dialog.accept()
    window = MainWindow()
    single, mixed = window.pallet_page, window.mixed_page
    for combo in (modes, single.layer_mode, mixed.layer_mode):
        assert combo.currentData() == "bond"
        tips = [combo.itemData(i, Qt.ItemDataRole.ToolTipRole) for i in range(3)]
        assert all(tips) and len(set(tips)) == 3 and combo.toolTip() == tips[1]
    assert single.allow_loss.isChecked() and mixed.allow_loss.isChecked()
    assert dialog.fields["optimization.alternate_layers"].isHidden()
    assert single.alternate.isHidden() and mixed.alternate.isHidden()
    mixed.layer_mode.setCurrentIndex(2)
    assert single.layer_mode.currentData() == "vertical"
    assert not single.alternate.isEnabled() and not mixed.allow_loss.isEnabled()
    assert "точно над" in mixed.layer_mode.toolTip()
    single.layer_mode.setCurrentIndex(0)
    mixed.allow_loss.setChecked(False)
    assert mixed.layer_mode.currentData() == "auto" and not single.allow_loss.isChecked()
    assert not single.alternate.isHidden() and not mixed.alternate.isHidden()
    mixed.alternate.setChecked(False)
    assert not single.alternate.isChecked() and not mixed.allow_loss.isEnabled()
    saved = Project.from_dict(window._collect_from_widgets().to_dict())
    assert saved.optimization.layer_mode == "auto" and not saved.optimization.allow_capacity_loss
    window.close()


def test_bonded_project_reopens_with_both_results(app, tmp_path, monkeypatch):
    window = MainWindow()
    page = window.pallet_page
    page.pallet_length.setValue(600)
    page.pallet_width.setValue(700)
    page.box_length.setValue(300)
    page.box_width.setValue(200)
    page.box_quantity.setValue(360)
    page.layer_mode.setCurrentIndex(1)
    page.allow_loss.setChecked(True)
    page.add_to_mixed.click()
    page.calculate_button.click()
    wait_for_calculation(window)
    assert window.pallet_variants[0].alternating_used
    window.mixed_page.calculate()
    wait_for_calculation(window)
    expected = window.mixed_page.pallets
    assert expected
    path = tmp_path/'layers.json'
    window._save_to(path)
    window.close()
    other = MainWindow()
    monkeypatch.setattr("main.QFileDialog.getOpenFileName", lambda *args: (str(path), ""))
    other.open_project()
    wait_for_calculation(other)
    assert other.pallet_page.layer_mode.currentData() == "bond"
    assert other.mixed_page.allow_loss.isChecked()
    assert other.pallet_variants[0].alternating_used and other.mixed_page.pallets == expected
    other.close()


def test_truck_export_preserves_short_bundle_above_unequal_layers(app, monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    from shapely import box
    from models.manual_layer import ManualLayer, ManualPlacement
    from optimization.box_order import BoxOrder, load_boxes
    from optimization.search_control import SearchControl
    from visualization.pallet_scene import prepare_pallet_scene

    window = MainWindow()
    project = window.project
    levels = [[ManualPlacement(400*i, 0) for i in range(n)] for n in (3, 2, 1)]
    layer = ManualLayer(box(0, 0, 400, 400), project.pallet, project.bundle, levels[0], levels=levels)
    window.box_scene = prepare_pallet_scene(layer, geometry=layer.geometry, manual=True,
                                            control=SearchControl())
    truck = window.truck_page
    truck.box_order = BoxOrder(LoadedPallet(1200, 800, 744, 120), 144, 3, 200, 20,
                               quantity=103, layer_sizes=layer.layer_sizes)
    truck.result = load_boxes(order=truck.box_order, length_mm=truck.length.value(),
                              width_mm=truck.width.value(), height_mm=truck.height.value(),
                              control=SearchControl())
    captured = []

    def picture(plotter, scene):
        captured.append(scene)
        return QImage(32, 32, QImage.Format_RGB32)

    monkeypatch.setattr("pyvista.Plotter", MagicMock())
    monkeypatch.setattr("gui.truck_export.render_pallet", picture)
    export_report(window, tmp_path / "103.png", QProgressDialog())
    window.close()
    scene, = captured
    assert (scene.layers, scene.bundle_count) == (3, 6)
    top = scene.batches[-1]
    assert top.origins[:, 2].tolist() == [544]
    assert max(pt[2] for pt in top.mesh[0]) == 30


def test_gap_box_order_and_invalidation(app):
    window = MainWindow()
    truck = window.truck_page
    truck.length.setValue(2400)
    truck.width.setValue(800)
    truck.gap.setValue(20)
    window.calculate_pallet()
    wait_for_calculation(window)
    truck.calculate.click()
    wait_for_calculation(window)
    assert len(truck.result.placements) == 1
    assert window.project.truck.gap_mm == 20
    truck.gap.setValue(0)
    assert truck.result is None and not truck.export.isEnabled()
    window.close()


def test_compact_card_selected_pallet_and_layer(app, monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    from gui.pallet_export import selected_card

    window = MainWindow()
    page = window.pallet_page
    assert not page.export_card.isEnabled()
    page.box_quantity.setValue(2753)
    window.calculate_pallet()
    wait_for_calculation(window)
    assert page.export_card.isEnabled()
    captured = []

    def picture(plotter, scene):
        captured.append(scene)
        image = QImage(100, 80, QImage.Format_RGB32)
        image.fill(0xff99ddff)
        return image

    monkeypatch.setattr("pyvista.Plotter", MagicMock())
    monkeypatch.setattr("gui.pallet_export.render_pallet", picture)
    full = selected_card(window)
    assert "1–2" in full.title and len(full.pages) == 1
    assert full.pages[0].rows[0].cells[-2:] == ("64", "1280")
    page.order_selector.setCurrentIndex(1)
    page.viewport.layer_selector.setValue(2)
    original = page.viewport.full_scene
    last = selected_card(window)
    assert "№ 3" in last.title and "Штриховка" in last.footer
    assert [row.cells[-2:] for row in last.pages[0].rows] == [("9", "180"), ("1", "13")]
    assert "130" in last.pages[0].rows[1].cells[1]
    path = tmp_path / "Карта.png"
    monkeypatch.setattr("gui.pallet_export.QFileDialog.getSaveFileName",
                        lambda *args: (str(path.with_suffix("")), ""))
    monkeypatch.setattr("gui.pallet_export.QMessageBox.warning", lambda *args: pytest.fail(str(args)))
    page.export_card.click()
    saved = QImage(str(path))
    assert (saved.width(), saved.height()) == (2480, 3508)
    assert page.viewport.full_scene is original and captured[-1] is original
    assert page.viewport.layer_selector.value() == 2 and page.order_selector.currentIndex() == 1
    page.box_length.setValue(410)
    assert not page.export_card.isEnabled()
    with pytest.raises(ValueError):
        selected_card(window)
    window.close()


def test_export_layer_set_and_cancel(app, tmp_path):
    from unittest.mock import Mock
    from gui.pallet_export import save_layers

    window = MainWindow()
    page = window.pallet_page
    assert not page.export_layers.isEnabled()
    page.box_quantity.setValue(993)
    window.calculate_pallet()
    wait_for_calculation(window)
    page.viewport.layer_selector.setValue(2)
    scene = page.viewport.full_scene
    assert page.export_layers.isEnabled()
    tmp_path = tmp_path / "Экспорт"
    tmp_path.mkdir()
    existing = tmp_path / f"{window.project.name} - послойные схемы - паллета 1"
    existing.mkdir()
    folder = save_layers(window, tmp_path, QProgressDialog())
    files = sorted(folder.glob("*.png"))
    assert folder.name == existing.name+" (2)" and not list(existing.iterdir())
    assert all(p.name.startswith(existing.name+" - ") for p in files)
    assert [p.stem[-1] for p in files] == ["A", "B", "C"]
    assert all(QImage(str(path)).height() == 3508 for path in files)
    progress = Mock()
    progress.wasCanceled.side_effect = [False, True]
    assert save_layers(window, tmp_path, progress) is None
    assert set(tmp_path.iterdir()) == {folder, existing}
    assert page.viewport.layer_selector.value() == 2 and page.viewport.full_scene is scene
    page.box_width.setValue(310)
    assert not page.export_layers.isEnabled()
    window.close()


def test_mixed_card_selected_level_names_and_quantities(app, monkeypatch, tmp_path):
    from gui.pallet_export import selected_mixed_card
    from models.project import BundleSettings, OrderItem

    window = MainWindow()
    page = window.mixed_page
    assert not page.export_card.isEnabled()
    window.project.order = [OrderItem("Короб", 3, BundleSettings("rectangular", 600, 400, 10, 40)),
                            OrderItem("Вставка", 10, BundleSettings("rectangular", 600, 400, 10, 20))]
    window.project.order[1].set_boxes(193)
    window.pallet_page.max_height.setValue(944)
    page.load()
    page.calculate()
    wait_for_calculation(window)
    page.view.layer_selector.setValue(2)
    page.table.item(1, 0).setText("Вкладыш")
    scene = page.view.full_scene
    monkeypatch.setattr("gui.pallet_export._picture", lambda _: QImage(32, 32, QImage.Format_RGB32))
    doc = selected_mixed_card(page)
    rows = [r.cells for sheet in doc.pages for r in sheet.rows]
    assert [r[-1] for r in rows] == ["120", "180", "13", "313"]
    assert rows[2][2].endswith("130")
    assert rows[-1][-2] == "13" and rows[2][1] == "Вкладыш · неполная"
    assert len(doc.pages) == 1
    path = tmp_path / "Карта.png"
    monkeypatch.setattr("gui.pallet_export.QFileDialog.getSaveFileName", lambda *args: (str(path), ""))
    monkeypatch.setattr("gui.pallet_export.QMessageBox.warning", lambda *args: pytest.fail(str(args)))
    page.export_card.click()
    assert QImage(str(path)).height() == 3508
    from gui.pallet_export import selected_mixed_data
    from reports.steps import step_documents

    steps = step_documents(selected_mixed_data(page), window.project)
    assert [doc.pages[0].rows[-1].cells[-1] for _, doc in steps] == ["140", "20", "80", "73"]
    assert len({doc.pages[0].figure_height for _, doc in steps}) == 1
    assert steps[-1][1].pages[0].rows[0].cells[2].endswith("130")
    monkeypatch.setattr("gui.pallet_export.QFileDialog.getExistingDirectory", lambda *args: str(tmp_path))
    page.export_steps.click()
    sheets = sorted(tmp_path.glob("*/*.png"))
    assert len(sheets) == 4 and QImage(str(sheets[1])).height() == 3508
    assert page.view.full_scene is scene and page.view.layer_selector.value() == 2
    window.pallet_page.base_height.setValue(150)
    assert not page.export_card.isEnabled() and not page.export_steps.isEnabled()
    with pytest.raises(ValueError):
        selected_mixed_card(page)
    window.close()


def test_mixed_card_long_table(app):
    from models.project import BundleSettings, OrderItem, Project
    from reports.data import mixed_pallets
    from reports.mixed import mixed_card

    project = Project(order=[OrderItem(f"Длинное название изделия № {i+1}", 1,
                                       BundleSettings("rectangular", 100, 100)) for i in range(32)])
    pallet = [Placement(i, i%8*100, i//8*100, 144, False) for i in range(32)]
    data = next(mixed_pallets(project, [pallet]))
    doc = mixed_card(data, QImage(32, 32, QImage.Format_RGB32))
    assert len(doc.pages) > 1
    rows = [r.cells for sheet in doc.pages for r in sheet.rows]
    assert [int(r[0]) for r in rows[:-1]] == list(range(1, 33))
    assert rows[-1][-2:] == ("32", "640")
    for index in range(len(doc.pages)):
        assert not doc.image(index, 100).isNull()


def test_truck_card_many_types_and_scaled_gap(app):
    from PySide6.QtCore import QRectF
    from reports.data import TruckData
    from reports.truck import floor_rectangles, truck_card
    from optimization.rectangular import RectPlacement
    from optimization.truck import LoadedPallet, TruckLayout

    loads = tuple(LoadedPallet(800, 1200, 500+i, i+1) for i in range(32))
    slots = tuple(RectPlacement(i % 16 * 820, i // 16 * 1220, 800, 1200, False) for i in range(32))
    layout = TruckLayout(slots, 0, 528, 30720000, 92.2, numbers=tuple(range(1, 33)))
    data = TruckData("Контроль", (13600, 2450, 2700), 20, layout,
                     tuple(range(32)), tuple(range(32)), loads, None)
    floor, rects = floor_rectangles(data, QRectF(0, 0, 1360, 300))
    assert rects[0].bottomLeft() == floor.bottomLeft()
    assert rects[1].left()-rects[0].right() == pytest.approx(2)
    assert rects[0].top()-rects[16].bottom() == pytest.approx(2)
    doc = truck_card(data, order_loads=loads, mixed=True)
    assert len(doc.pages) > 1 and "Расстояние между паллетами   20 мм" in doc.project
    rows = [r.cells for page in doc.pages for r in page.rows]
    assert len(rows) == 33 and rows[-1][-1] == "528"
    assert sum(int(row[-1]) for row in rows[:-1]) == 528
    assert all(not doc.image(i).isNull() for i in range(len(doc.pages)))


def test_sheet_dialog_apply_and_cancel(app, monkeypatch):
    from PySide6.QtWidgets import QComboBox, QDialog
    from reports.layout import Sheet

    window = MainWindow()
    assert window.sheet == Sheet()

    def choose(dialog):
        paper, orientation = dialog.findChildren(QComboBox)
        paper.setCurrentText("A3")
        orientation.setCurrentIndex(orientation.findData("landscape"))
        return QDialog.Accepted

    monkeypatch.setattr(QDialog, "exec", choose)
    window.sheet_action.trigger()
    assert window.sheet == Sheet("A3", "landscape")

    def cancel(dialog):
        paper, orientation = dialog.findChildren(QComboBox)
        assert paper.currentText() == "A3" and orientation.currentData() == "landscape"
        paper.setCurrentText("A4")
        return QDialog.Rejected

    monkeypatch.setattr(QDialog, "exec", cancel)
    window.sheet_action.trigger()
    assert window.sheet == Sheet("A3", "landscape")
    window.close()


@pytest.mark.parametrize("paper,orientation,width,height", [
    ("A4", "portrait", 210, 297), ("A4", "landscape", 297, 210),
    ("A3", "portrait", 297, 420), ("A3", "landscape", 420, 297)])
def test_production_sheet_sizes(app, paper, orientation, width, height):
    from models.project import BundleSettings, OrderItem, Project
    from reports.data import mixed_pallets
    from reports.layout import Sheet
    from reports.mixed import mixed_card
    from reports.steps import step_documents

    project = Project(order=[OrderItem(f"Короб № {i+1}", 1, BundleSettings("rectangular", 100, 100))
                             for i in range(32)])
    pallet = [Placement(i, i%8*100, i//8*100, 144, False) for i in range(32)]
    data = next(mixed_pallets(project, [pallet]))
    sheet = Sheet(paper, orientation)
    picture = QImage(32, 32, QImage.Format_RGB32)
    picture.fill(0xff99ddff)
    for doc in (mixed_card(data, picture, sheet=sheet), step_documents(data, project, sheet=sheet)[0][1]):
        page = doc.page_layout()
        assert (page.fullRect().width(), page.fullRect().height()) == (width, height)
        assert page.paintRect() == page.fullRect()
        assert doc.sheet == sheet
        rows = [r.cells for page in doc.pages for r in page.rows]
        assert [int(r[0]) for r in rows[:-1]] == list(range(1, 33))
        for index in range(len(doc.pages)):
            image = doc.image(index, dpi=100)
            assert (image.width(), image.height()) == (round(width*100/25.4), round(height*100/25.4))


def test_mixed_table_compact_columns(app):
    from geometry.dxf_importer import import_dxf

    window = MainWindow()
    source, mixed = window.pallet_page, window.mixed_page
    source.add_to_mixed.click()
    path = Path(__file__).parent / "fixtures" / "l_shape.dxf"
    source.set_dxf_geometry(path, import_dxf(path).candidates[0])
    source.bundle_mode.setCurrentIndex(source.bundle_mode.findData("polygonal_stack"))
    source.max_overhang.setValue(100)
    source.add_to_mixed.click()
    table = mixed.table
    assert table.horizontalHeader().length() < 1880, [table.columnWidth(i) for i in range(17)]
    for col in (13, 14, 15):
        assert "мм" in table.horizontalHeaderItem(col).text()
        assert not table.cellWidget(1, col).suffix()
    window.close()


def test_truck_warning_tracks_actual_pallets(app):
    from gui.workspace import TruckWorkspace
    from optimization.search_control import SearchControl
    from optimization.truck import optimize_order_truck

    truck = TruckWorkspace()
    loads = [LoadedPallet(1200, 800, h, n) for h, n in
             [(900, 20), (2000, 50), (900, 20), (900, 7)]]
    truck.set_mixed_loads(loads, False)

    def calculate(height):
        truck.height.setValue(height)
        truck.show_layout(optimize_order_truck(length_mm=13600, width_mm=2450,
                          height_mm=height, loads=loads, control=SearchControl()))

    calculate(1000)
    assert "Номера загруженных паллет: 1, 3–4" in truck.load_warning.text()
    assert "Загружено коробок: 47" in truck.load_warning.text()
    assert "Осталось паллет: 1 · коробок: 50" in truck.load_warning.text()
    calculate(800)
    assert "Загружено паллет: 0 из 4" in truck.load_warning.text()
    assert "Номера" not in truck.load_warning.text()
    assert "Выше кузова" in truck.load_warning.text()
    truck.clear_result()
    assert truck.load_warning.isHidden()
    calculate(2100)
    assert truck.load_warning.isHidden() and not truck.load_warning.text()
    truck.close()


def test_title_tracks_project_file_and_active_tab(app, tmp_path, monkeypatch):
    window = MainWindow()
    try:
        path = tmp_path / "Заказ 2041.json"
        window._save_to(path)
        assert window.windowTitle() == "Заказ 2041 — Паллетизация — Palletization Lab"
        window.tabs.setCurrentWidget(window.mixed_page)
        assert window.windowTitle() == "Заказ 2041 — Сборный груз — Palletization Lab"
        monkeypatch.setattr("main.QInputDialog.getText", lambda *a, **kw: ("Смена Б", True))
        window.new_project()
        assert window.windowTitle().startswith("Смена Б")
        assert "Заказ 2041" not in window.windowTitle()
        window._save_to(tmp_path / "Копия.json")
        assert window.windowTitle().startswith("Копия (Смена Б) — ")
        window._save_to(tmp_path / "Смена Б.json")
        assert window.windowTitle().count("Смена Б") == 1
        monkeypatch.setattr("main.QFileDialog.getOpenFileName", lambda *args: (str(path), ""))
        window.open_project()
        assert window.windowTitle().startswith("Заказ 2041 — ")
        assert "Смена Б" not in window.windowTitle()
    finally:
        window.close()


def test_compact_vertical_order_is_selected_first(app):
    window = MainWindow()
    page = window.pallet_page
    page.box_length.setValue(286)
    page.box_width.setValue(253)
    page.box_quantity.setValue(800)
    page.max_overhang.setValue(100)
    page.layer_mode.setCurrentIndex(page.layer_mode.findData("vertical"))
    window.calculate_pallet()
    wait_for_calculation(window)
    assert page.variant_selector.currentIndex() == 0
    assert window.box_plan.pallet_count == 1
    load = window.box_plan.last
    assert (load.length_mm, load.width_mm, load.height_mm, load.boxes) == (1265, 858, 744, 800)
    window.close()


def test_auto_group_preview_and_return_to_pallets(app, tmp_path, monkeypatch):
    window = MainWindow()
    page = window.mixed_page
    page.add()
    page.add()
    page.table.cellWidget(0, 9).setValue(17)
    page.table.cellWidget(1, 9).setValue(3)
    page.auto.setChecked(True)

    def labels():
        return [page.ranges.itemText(i) for i in range(page.ranges.count())]

    assert labels() == ["Группа № 3", "Группа № 17"]
    page.ranges.setCurrentIndex(1)
    assert not page.pallets
    page.calculate()
    wait_for_calculation(window)
    assert page.shown == 2 and page.ranges.currentText() == "Группа № 17"
    assert page.ranges.currentData() == (2, 2)
    path = tmp_path / "Группы.json"
    window._save_to(path)
    monkeypatch.setattr("main.QFileDialog.getOpenFileName", lambda *args: (str(path), ""))
    window.open_project()
    wait_for_calculation(window)
    assert page.shown == 2 and page.ranges.currentText() == "Группа № 17"
    assert page.table.item(1, 4).text() == "0"
    page.ranges.setCurrentIndex(0)
    wait_for_calculation(window)
    assert page.shown == 1 and page.ranges.currentText() == "Группа № 3"
    assert page.table.item(0, 4).text() == "0"
    assert page.selector.isHidden()
    page.auto.setChecked(False)
    page.calculate()
    wait_for_calculation(window)
    assert labels() == ["Паллета 1", "Паллета 2"]
    window.close()
