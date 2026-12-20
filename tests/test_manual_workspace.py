from pathlib import Path
import sys
from time import monotonic
from unittest.mock import Mock, patch

import pytest

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from geometry.dxf_importer import import_dxf
from gui.manual_layer_dialog import ManualLayerDialog
from main import MainWindow
from storage.project_manager import load_project, save_project


@pytest.fixture(autouse=True)
def fail_on_unexpected_message_box(monkeypatch):
    def unexpected(parent, title, message, *args, **kwargs):
        pytest.fail(f"{title}: {message}", pytrace=False)

    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(f"main.QMessageBox.{name}", unexpected)


def wait_for_calculation(window, *, timeout=5):
    deadline = monotonic() + timeout
    while window.calculation is not None and monotonic() < deadline:
        QTest.qWait(5)
    assert window.calculation is None


def test_manual_editor_and_saved_results_reopen(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    page = window.pallet_page
    page.pallet_length.setValue(400)
    page.pallet_width.setValue(500)
    page.box_length.setValue(300)
    page.box_width.setValue(200)
    window.calculate_pallet()
    wait_for_calculation(window)
    window.select_pallet_variant(1)
    wait_for_calculation(window)
    automatic = save_project(window.project, tmp_path / "auto")

    page.pallet_length.setValue(1200)
    page.pallet_width.setValue(800)
    source = (Path(__file__).parent / "fixtures" / "l_shape.dxf").resolve()
    candidate = import_dxf(source).candidates[0]
    window.dxf_path = str(source)
    page.set_dxf_geometry(str(source), candidate)
    page.bundle_mode.setCurrentIndex(1)
    window._collect_from_widgets()
    layer = window.manual_layer()
    dialog = ManualLayerDialog(layer, window)
    dialog.show()
    app.processEvents()
    canvas = dialog.view.viewport()

    def point(x, y):
        return dialog.view.mapFromScene(QPointF(x, -y))

    dialog.start_placement(False)
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point(0, 0))
    assert len(layer.placements) == 1
    dialog.duplicate()
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point(0, 0))
    assert "пересекаются" in dialog.warning.text()
    assert len(layer.placements) == 2
    dialog.duplicate()
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point(600, 400))
    assert len(layer.placements) == 3

    dialog.rotate()
    assert layer.placements[2].rotated
    position = layer.profile(layer.placements[2]).representative_point()
    start = point(position.x, position.y)
    finish = point(position.x + 30, position.y + 30)
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas, finish)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=finish)
    assert layer.placements[2].x_mm > 600
    dialog.remove()
    assert len(layer.placements) == 2
    dialog.start_placement(False)
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point(1200, 0))
    assert len(layer.placements) == 3
    assert "За рабочей областью" in dialog.warning.text()
    assert "пересекаются" in dialog.warning.text()
    assert not dialog.apply_button.isEnabled()
    dialog.accept()
    assert not dialog.result()
    dialog.remove()
    dialog.selected = 1
    dialog.remove()
    for x in (200, 400):
        dialog.start_placement(False)
        dialog.place(x, 0)
    assert dialog.apply_button.isEnabled()

    def accept_edited_layer(draft, parent):
        draft.placements[:] = dialog.layer.placements
        return Mock(exec=Mock(return_value=QDialog.DialogCode.Accepted))

    with patch("main.ManualLayerDialog", side_effect=accept_edited_layer):
        window.edit_manual_layer()
    wait_for_calculation(window)
    assert window.project.manual_active
    assert page.results_table.item(0, 1).text() == "3"
    manual = tmp_path / "manual"
    window._save_to(manual / "project.json")

    reopened = MainWindow()

    def open_project(path):
        with patch("main.ensure_projects_root", return_value=tmp_path), patch(
            "main.QFileDialog.getOpenFileName", return_value=(str(path), "")
        ):
            reopened.open_project()
        wait_for_calculation(reopened)

    open_project(manual / "project.json")
    assert reopened.project.manual_layer == layer.placements
    assert reopened.pallet_page.results_table.item(0, 1).text() == "3"
    open_project(automatic)
    assert reopened.pallet_page.variant_selector.currentIndex() == 1
    assert not reopened.project.manual_active
    with patch("main.QInputDialog.getText", return_value=("Новый", True)):
        reopened.new_project()
    assert not reopened.pallet_variants
    assert reopened.pallet_page.results_table.item(0, 1).text() == "—"
    dialog.close()
    window.close()
    reopened.close()


def test_truck_uses_selected_loaded_dimensions_and_clears_stale_plan(monkeypatch):
    from models.manual_layer import ManualPlacement

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    window.pallet_page.max_overhang.setValue(50)
    window.pallet_page.support.setValue(50)
    window.calculate_pallet()
    wait_for_calculation(window)
    truck = window.truck_page
    assert truck.loaded_pallet.length_mm == 1300
    assert truck.loaded_pallet.width_mm == 900
    truck.length.setValue(1300)
    truck.width.setValue(900)
    truck.pallet_count.setValue(2)
    truck.calculate.click()
    wait_for_calculation(window)
    assert "Загружено паллет: 1" in truck.summary.text()
    assert len(truck.plan.scene().items()) == 2
    truck.height.setValue(100)
    assert "не рассчитана" in truck.summary.text()
    truck.calculate.click()
    wait_for_calculation(window)
    assert "выше кузова" in truck.summary.text()

    source = (Path(__file__).parent / "fixtures" / "l_shape.dxf").resolve()
    candidate = import_dxf(source).candidates[0]
    window.pallet_page.set_dxf_geometry(str(source), candidate)
    window.project.manual_layer = [ManualPlacement(-250, -20)]
    window.show_manual_layer(window.manual_layer())
    wait_for_calculation(window)
    assert truck.loaded_pallet.length_mm == 1450
    assert truck.loaded_pallet.width_mm == 820
    window.clear_pallet_results()
    assert not truck.calculate.isEnabled()
    window.close()


def test_cancel_button_stops_worker_and_keeps_partial_result(monkeypatch):
    from threading import Event, get_ident

    from optimization.search_control import SearchStopped

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    gui_thread = get_ident()
    received = []
    pause = Event()

    def calculate(*, control):
        assert get_ident() != gui_thread
        try:
            control.progress(40, "Проверка")
            while True:
                pause.wait(0.002)
                control.checkpoint()
        except SearchStopped:
            return "частичный результат"

    window.start_calculation("Проверка", calculate, lambda result, reason: received.append((result, reason)))
    try:
        deadline = monotonic() + 3
        while window.calculation_dialog.bar.value() != 40 and monotonic() < deadline:
            QTest.qWait(5)
        assert window.calculation_dialog.bar.value() == 40
    finally:
        if window.calculation_dialog is not None:
            window.calculation_dialog.cancel_button.click()
            wait_for_calculation(window)
    assert received == [("частичный результат", "Расчёт отменён.")]
    window.close()


def test_cancel_render_phase_leaves_existing_pallet_scene(monkeypatch):
    from threading import Event

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    window.calculate_pallet()
    wait_for_calculation(window)
    previous = window.project.results["rectangular_variants"]
    previous_text = window.pallet_page.viewport._label.text()
    pause = Event()

    def prepare(*args, control, **kwargs):
        control.progress(40, "Подготовка 3D")
        while not pause.wait(0.002):
            control.checkpoint()

    monkeypatch.setattr("main.prepare_pallet_scene", prepare)
    window.pallet_page.box_length.setValue(350)
    window.calculate_pallet()
    try:
        deadline = monotonic() + timeout
        while window.calculation_dialog.bar.value() < 70 and monotonic() < deadline:
            QTest.qWait(5)
        assert window.calculation_dialog.bar.value() == 74
    finally:
        if window.calculation_dialog is not None:
            window.calculation_dialog.cancel_button.click()
            wait_for_calculation(window)
    assert window.project.results["rectangular_variants"] is previous
    assert window.pallet_page.viewport._label.text() == previous_text
    assert "отменена" in window.statusBar().currentMessage()
    window.close()


def test_save_as_uses_named_json_and_save_after_open_reuses_it(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    window.project.name = "Смена 1"
    output = tmp_path / "схема для цеха.json"

    def choose_file(dialog):
        assert dialog.acceptMode() == QFileDialog.AcceptMode.AcceptSave
        assert dialog.fileMode() == QFileDialog.FileMode.AnyFile
        assert dialog.defaultSuffix() == "json"
        assert Path(dialog.selectedFiles()[0]).name == "Смена 1.json"
        dialog.selectFile(str(output.with_suffix("")))
        return QDialog.DialogCode.Accepted

    with patch("main.ensure_projects_root", return_value=tmp_path), patch.object(QFileDialog, "exec", choose_file):
        window.save_project()
    assert window.project_file == output
    assert output.is_file()
    assert not (tmp_path / "project.json").exists()

    reopened = MainWindow()
    with patch("main.ensure_projects_root", return_value=tmp_path), patch(
        "main.QFileDialog.getOpenFileName", return_value=(str(output), "")
    ):
        reopened.open_project()
    reopened.pallet_page.box_length.setValue(345)
    reopened.save_project()
    restored, _ = load_project(output)
    assert restored.bundle.box_length_mm == 345
    assert restored.name == "Смена 1"
    assert not (tmp_path / "project.json").exists()
    reopened.close()
    window.close()


def test_mixed_order_ui(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    page = window.mixed_page
    page.add()
    page.table.cellWidget(0, 3).setValue(65)
    page.calculate()
    wait_for_calculation(window)
    assert len(page.pallets) == 2
    page.selector.setValue(2)
    wait_for_calculation(window)
    assert page.table.item(0, 4).text() == "1"
    page.auto.setChecked(True)
    assert window.project.auto_quantity and not page.pallets
    window.close()


def test_mixed_manual_selected_pallet(monkeypatch):
    from gui.mixed_manual import MixedDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    page = window.mixed_page
    page.add()
    page.table.cellWidget(0, 3).setValue(65)
    page.calculate()
    wait_for_calculation(window)
    page.selector.setValue(2)
    wait_for_calculation(window)
    first = list(page.pallets[0])

    def edit(dialog):
        dialog.repeat.setChecked(False)
        dialog.selected = 0
        dialog.rotate()
        dialog.duplicate()
        dialog.place(-150, -150)
        assert "свес" in dialog.warning.text()
        assert "Сверх заказа" in dialog.warning.text()
        assert not dialog.apply_button.isEnabled()
        dialog.remove()
        dialog.selected = 0
        dialog.finish_move(QPointF(100, -100))
        assert dialog.apply_button.isEnabled()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(MixedDialog, "exec", edit)
    page.edit()
    wait_for_calculation(window)
    assert page.selector.value() == 2 and page.pallets[0] == first
    assert len(page.pallets[1]) == 1
    assert page.table.item(0, 6).text() == "0"
    monkeypatch.setattr(MixedDialog, "exec", lambda dialog: QDialog.DialogCode.Rejected)
    page.edit()
    assert len(page.pallets[1]) == 1 and window.calculation is None
    window.close()


def test_manual_mixed_levels_and_drag():
    from gui.mixed_manual import MixedDialog
    from models.project import Project
    from tests.test_mixed import item

    app = QApplication.instance() or QApplication([])
    project = Project(order=[item(200, 200, 120, 1), item(100, 100, 50, 2)])
    dialog = MixedDialog(project, [])
    dialog.repeat.setChecked(False)
    dialog.show()
    app.processEvents()
    dialog.start_placement(False)
    dialog.place(0, 0)
    dialog.level.setCurrentIndex(1)
    dialog.types.setCurrentIndex(1)
    dialog.start_placement(False)
    dialog.place(0, 0)
    assert not dialog.layer.warnings()
    dialog.finish_move(QPointF(300, 0))
    assert "нет опоры" in dialog.warning.text()
    lower, upper = dialog.layer.positions()
    assert upper.z == lower.z + 120 and upper.item == 1
    assert lower.x == 0 and upper.x == 300
    dialog.remove()
    assert dialog.layer.positions() == [lower]
    dialog.close()


def test_repeated_manual_order_feeds_truck(monkeypatch):
    from gui.mixed_manual import MixedDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    page = window.mixed_page
    page.add()
    page.table.cellWidget(0, 14).setValue(150)
    page.table.cellWidget(0, 3).setValue(17)

    def edit(dialog):
        dialog.show()
        app.processEvents()
        dialog.start_placement(False)
        dialog.place(-150, 0)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(MixedDialog, "exec", edit)
    page.edit()
    wait_for_calculation(window)
    truck = window.truck_page
    assert ([len(p) for p in page.pallets], truck.calculate.isEnabled()) == ([8, 8, 1], True)
    assert len({pos.z for pos in page.pallets[0]}) == 8
    assert truck.loaded_pallet.length_mm == 1350
    truck.calculate.click()
    wait_for_calculation(window)
    assert "Загружено паллет: 3" in truck.summary.text()
    assert "Загружено коробок: 340" in truck.summary.text()
    truck.height.setValue(400)
    truck.calculate.click()
    wait_for_calculation(window)
    assert "Загружено паллет: 1" in truck.summary.text()
    assert "Загружено коробок: 20" in truck.summary.text()
    page.table.cellWidget(0, 3).setValue(1)
    assert not truck.calculate.isEnabled()
    window.close()


def test_kit_controls_invalidate_truck_and_show_remainder(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    page = window.mixed_page
    page.add()
    page.add()
    for i in range(2):
        page.table.cellWidget(i, 7).setValue(3)
    page.table.cellWidget(0, 3).setValue(65)
    page.calculate()
    wait_for_calculation(window)
    assert page.table.cellWidget(0, 8).text() == "Макс"
    assert [len(pallet) for pallet in page.pallets] == [2]
    assert page.table.item(0, 6).text() == "64"
    assert window.truck_page.loaded_pallet.boxes == 40
    assert window.truck_page.calculate.isEnabled()
    page.table.cellWidget(0, 8).setValue(1)
    page.calculate()
    wait_for_calculation(window)
    assert len(page.pallets) == 1 and len(page.pallets[0]) == 2
    assert page.table.item(0, 6).text() == "64"
    assert window.truck_page.calculate.isEnabled()
    page.table.cellWidget(0, 7).setValue(0)
    assert not page.pallets and not window.truck_page.calculate.isEnabled()
    window.close()


def test_max_local_edits_require_equal_counts():
    from gui.mixed_manual import MixedDialog
    from tests.test_kits import linked, order

    app = QApplication.instance() or QApplication([])
    dialog = MixedDialog(order(linked(100, 2), linked(100, 2)), [])
    dialog.repeat.setChecked(False)
    dialog.start_placement(False)
    dialog.place(0, 0)
    assert not dialog.apply_button.isEnabled()
    dialog.repeat.setChecked(True)
    assert dialog.apply_button.isEnabled()
    dialog.repeat.setChecked(False)
    dialog.types.setCurrentIndex(1)
    dialog.start_placement(False)
    dialog.place(100, 0)
    assert dialog.apply_button.isEnabled()
    dialog.close()


def test_polygonal_workspace_and_file_menu(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QToolBar
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    assert not window.findChildren(QToolBar)
    actions = window.menuBar().actions()[0].menu().actions()
    for action in (window.new_action, window.open_action, window.save_action, window.save_as_action):
        assert action in actions and not action.shortcut().isEmpty()
    page = window.pallet_page
    source = (Path(__file__).parent / "fixtures" / "l_shape.dxf").resolve()
    window.dxf_path = str(source)
    page.set_dxf_geometry(str(source), import_dxf(source).candidates[0])
    page.pallet_length.setValue(165)
    page.pallet_width.setValue(90)
    page.max_overhang.setValue(0)
    page.bundle_mode.setCurrentIndex(page.bundle_mode.findData("polygonal"))
    assert not page.alternate.isEnabled()
    window.calculate_pallet()
    wait_for_calculation(window)
    assert [v.total_bundles for v in window.pallet_variants] == [2, 1]
    path = save_project(window.project, tmp_path / "contour", str(source))
    window.project, _ = load_project(path)
    window.dxf_path = window.project.bundle.dxf_source
    page.clear_dxf_geometry()
    assert window._restore_dxf_geometry()
    window._load_into_widgets()
    window.restore_pallet_results()
    wait_for_calculation(window)
    assert window.pallet_variant_mode == page.bundle_mode.currentData() == "polygonal"
    assert window.pallet_variants[0].polygonal
    window.close()


def test_multilayer_dxf_project(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    page = window.pallet_page
    source = (Path(__file__).parent / "fixtures" / "l_shape.dxf").resolve()
    window.dxf_path = str(source)
    page.set_dxf_geometry(str(source), import_dxf(source).candidates[0])
    page.pallet_length.setValue(165)
    page.pallet_width.setValue(90)
    page.base_height.setValue(144)
    page.max_height.setValue(744)
    page.single_height.setValue(10)
    page.boxes_count.setValue(20)
    page.max_overhang.setValue(0)
    page.bundle_mode.setCurrentIndex(page.bundle_mode.findData("polygonal_stack"))
    assert page.alternate.isEnabled() and page.support.isEnabled()
    window.calculate_pallet()
    wait_for_calculation(window)
    assert window.pallet_variants[0].total_bundles == 6
    path = save_project(window.project, tmp_path / "stack", str(source))
    window.project, _ = load_project(path)
    window.dxf_path = window.project.bundle.dxf_source
    window._load_into_widgets()
    assert window._restore_dxf_geometry()
    window.restore_pallet_results()
    wait_for_calculation(window)
    assert window.pallet_variant_mode == page.bundle_mode.currentData() == "polygonal_stack"
    assert window.truck_page.loaded_pallet.height_mm == 744
    assert page.results_table.item(3, 1).text() == "120"
    assert not page.results_table.isRowHidden(10)
    window.close()


def test_repeat_current_reserves_other_pallets_and_keeps_number(monkeypatch, tmp_path):
    from gui.mixed_manual import MixedDialog
    from models.mixed_manual import Piece

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    page = window.mixed_page
    page.add()
    page.table.cellWidget(0, 3).setValue(67)
    page.calculate()
    wait_for_calculation(window)
    page.selector.setValue(2)
    wait_for_calculation(window)
    original = list(page.pallets[0])

    def edit(dialog):
        assert dialog.repeat.isChecked() and dialog.repeat_order.isChecked()
        dialog.repeat_order.setChecked(False)
        dialog.layer.placements[:] = [Piece(100, 50, True)]
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(MixedDialog, "exec", edit)
    page.edit()
    wait_for_calculation(window)
    assert page.selector.value() == 2 and page.pallets[0] == original
    assert len(page.pallets) == 2
    assert [(p.x, p.y, p.z, p.rotated) for p in page.pallets[1]] == [
        (100, 50, z, True) for z in (144, 344, 544)]
    assert sum(load.boxes for load in page.loads) == 1340
    assert page.table.item(0, 6).text() == "0"
    path = tmp_path / "local.json"
    window._save_to(path)
    expected = page.pallets
    with patch("main.QFileDialog.getOpenFileName", return_value=(str(path), "")):
        window.open_project()
    wait_for_calculation(window)
    assert page.pallets == expected and page.shown == 2
    window.close()


def test_rectangular_variant_levels_save_reopen(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    page = window.pallet_page
    page.bundle_mode.setCurrentIndex(0)
    page.max_height.setValue(544)
    window.calculate_pallet()
    wait_for_calculation(window)
    variant = window.pallet_variants[0]
    dx, dy = variant.display_offset()
    assert page.edit_variant.isEnabled() and variant.layers == 2

    def change(dialog):
        p = (variant.layer_placements or [variant.placements])[0][0]
        first = dialog.layer.placements[0]
        assert (first.x_mm, first.y_mm) == (p.x_mm+dx, p.y_mm+dy)
        dialog.single_level.setCurrentIndex(1)
        dialog.selected = 0
        dialog.remove()
        assert dialog.apply_button.isEnabled()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ManualLayerDialog, "exec", change)
    page.edit_variant.click()
    wait_for_calculation(window)
    n = variant.bundles_per_layer
    assert window.box_template.layer_sizes == (n, n-1)
    assert window.box_scene.bundle_count == 2*n-1
    assert window.box_template.for_height(344).template.boxes == n*20
    output = tmp_path / "manual" / "project.json"
    window._save_to(output)
    reopened = MainWindow()
    with patch("main.ensure_projects_root", return_value=tmp_path), patch(
        "main.QFileDialog.getOpenFileName", return_value=(str(output), "")
    ):
        reopened.open_project()
    wait_for_calculation(reopened)
    assert reopened.project.manual_active
    assert reopened.box_template.layer_sizes == (n, n-1)
    assert reopened.box_scene.bundle_count == 2*n-1
    from gui.pallet_export import selected_card
    from PySide6.QtGui import QImage
    assert reopened.pallet_page.export_card.isEnabled()
    with patch("pyvista.Plotter"), patch("gui.pallet_export.render_pallet",
                                        return_value=QImage(32, 32, QImage.Format_RGB32)):
        card = selected_card(reopened)
    assert card.pages[0].rows[0].cells[-1] == str((2*n-1)*20)
    reopened.close()
    window.close()


def test_negative_allowance_roundtrip(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    page = window.pallet_page
    page.max_overhang.setValue(-20.5)
    page.write_project(window.project)
    assert window.project.pallet.max_overhang_mm == -20.5
    page.max_overhang.setValue(0)
    page.load_project(window.project)
    assert page.max_overhang.value() == -20.5
    window.deleteLater()
    app.processEvents()


def test_mixed_preview_matches_white_png_after_layer_and_strap_changes(monkeypatch):
    from models.project import Project
    from optimization.mixed import Placement
    from optimization.search_control import SearchControl
    from tests.test_mixed import item
    from visualization.pallet_scene import mixed_scene

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    view = window.mixed_page.view
    view.plotter = Mock()
    project = Project(order=[item(400, 300, 200, 2), item(300, 300, 200, 1)])
    scene = mixed_scene(project, [Placement(0, 0, 0, 144, False),
                                  Placement(0, 0, 0, 344, False),
                                  Placement(1, 400, 0, 144, False)], control=SearchControl())
    view.show_pallet_scene(scene)
    view.plotter.set_background.assert_called_once_with("white")
    view.layer_selector.setValue(2)
    view.plotter.reset_mock()
    view.refresh_straps()
    view.plotter.set_background.assert_called_once_with("white")
    view.plotter.add_axes.assert_not_called()
    assert view.layer_selector.value() == 2
    assert not view.drawn_pallet.groups[1][2][0].GetVisibility()
    assert not window.pallet_page.viewport.png_preview
    window.close()
