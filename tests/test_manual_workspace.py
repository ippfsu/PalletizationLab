from pathlib import Path
import sys
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from geometry.dxf_importer import import_dxf
from gui.manual_layer_dialog import ManualLayerDialog
from main import MainWindow
from storage.project_manager import save_project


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
    window.select_pallet_variant(1)
    automatic = save_project(window.project, tmp_path / "auto")

    page.pallet_length.setValue(1200)
    page.pallet_width.setValue(800)
    source = (Path(__file__).parent / "fixtures" / "l_shape.dxf").resolve()
    candidate = import_dxf(source).candidates[0]
    window.dxf_path = str(source)
    page.set_dxf_geometry(str(source), candidate)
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
    assert "пересекаются" in dialog.status.text()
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
    assert "За рабочей областью" in dialog.status.text()
    assert "пересекаются" in dialog.status.text()
    assert dialog.apply_button.isEnabled()

    def accept_edited_layer(draft, parent):
        draft.placements[:] = dialog.layer.placements
        return Mock(exec=Mock(return_value=QDialog.DialogCode.Accepted))

    with patch("main.ManualLayerDialog", side_effect=accept_edited_layer):
        window.edit_manual_layer()
    assert window.project.manual_active
    assert page.results_table.item(0, 1).text() == "3"
    manual = tmp_path / "manual"
    window._save_to(manual)

    reopened = MainWindow()

    def open_project(path):
        with patch("main.ensure_projects_root", return_value=tmp_path), patch(
            "main.QFileDialog.getOpenFileName", return_value=(str(path), "")
        ):
            reopened.open_project()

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
