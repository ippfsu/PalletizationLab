from collections import Counter

import pytest
from PySide6.QtWidgets import QApplication
from shapely import box

from gui.mixed_manual import MixedDialog
from models.mixed_manual import MixedLayer, Piece, excess
from models.project import Project
from optimization.mixed_support import MaterialSupport
from optimization.search_control import SearchControl
from tests.test_mixed import item


@pytest.mark.parametrize("offset,blocked", [(0, False), (4, False), (5, False), (6, True), (100, True)])
def test_support_matches_final_result(offset, blocked):
    project = Project(order=[item(100, 100, 100, 2)])
    layer = MixedLayer(project, [])
    layer.placements.append(Piece(0, 0))
    layer.z += 100
    layer.placements.append(Piece(offset, 0))
    report = layer.validate()
    assert bool(report.errors) == blocked
    fraction, z = MaterialSupport(project, SearchControl()).minimum(layer.positions())
    assert report.minimum == pytest.approx((100*fraction, z))
    assert not layer.validate(repeat=True).errors
    layer.z -= 100
    assert layer.validate().invalid == report.invalid


def test_hidden_collision_blocks_local_accept_but_not_clean_template():
    app = QApplication.instance() or QApplication([])
    dialog = MixedDialog(Project(order=[item(100, 100, 100, 3)]), [])
    dialog.repeat.setChecked(False)
    dialog.apply_placement(Piece(0, 0), None)
    dialog.apply_placement(Piece(0, 0), None)
    dialog.level.setCurrentIndex(1)
    dialog.apply_placement(Piece(0, 0), None)
    dialog.accept()
    assert not dialog.result() and "пересекаются" in dialog.warning.text()
    dialog.repeat.setChecked(True)
    assert dialog.apply_button.isEnabled()
    dialog.close()


def test_bounds_and_material_are_distinct():
    project = Project(order=[item(100, 100, 100, 1), item(20, 20, 100, 1)])
    layer = MixedLayer(project, [])
    layer.shapes[0, False, False, False] = box(0, 0, 100, 100).difference(box(50, 50, 110, 110))
    layer.placements.extend([Piece(0, 0), Piece(60, 60, item=1)])
    project.order[0].bundle.mode = "polygonal"
    assert not layer.warnings()
    project.order[0].bundle.mode = "dxf_bounds"
    assert "габаритов" in layer.warnings()
    layer.placements.pop()
    layer.z += 100
    layer.placements.append(Piece(60, 60, item=1))
    assert layer.validate().minimum[0] == 0


def test_short_last_bundle_and_auto_quantity():
    project = Project(order=[item(100, 100, 100, 2)])
    project.order[0].bundle.boxes_per_bundle = 20
    project.order[0].set_boxes(23)
    assert not excess(project, Counter({0: 2}))
    assert excess(project, Counter({0: 3}))
    project.auto_quantity = True
    assert not excess(project, Counter({0: 3}))


def test_vertical_requires_matching_item():
    project = Project(order=[item(100, 100, 100, 1), item(100, 100, 100, 1)])
    project.optimization.layer_mode = "vertical"
    layer = MixedLayer(project, [])
    layer.placements.append(Piece(0, 0))
    layer.z += 100
    layer.placements.append(Piece(0, 0, item=1))
    assert "стопок" in layer.warnings()


def test_invalid_repeated_result_never_replaces_previous_pallet():
    from types import SimpleNamespace
    from gui.mixed import MixedPage
    from optimization.mixed import Placement

    project = Project(order=[item(100, 100, 100, 2)])
    original = [[Placement(0, 0, 0, 144, False)]]

    def run(title, calculate, done, prepare):
        with pytest.raises(ValueError, match="пересекаются"):
            prepare(([original[0]*2], None), control=SearchControl())

    page = SimpleNamespace(window=SimpleNamespace(start_calculation=run), pallets=original)
    MixedPage.run_layout(page, project, None, template=(Piece(0, 0),))
    assert page.pallets == original


def test_error_navigation_highlights_material_and_stock():
    app = QApplication.instance() or QApplication([])
    project = Project(order=[item(100, 100, 100, 3)])
    dialog = MixedDialog(project, [])
    dialog.repeat.setChecked(False)
    dialog.apply_placement(Piece(0, 0), None)
    dialog.copy_to(dialog.layer.z + 100)
    dialog.translate_selection(10, 0)
    dialog.level.setCurrentIndex(0)
    assert not dialog.apply_button.isEnabled()
    dialog.locate.click()
    assert dialog.level.currentIndex() == 1
    assert "90.00%" in dialog.details.text()
    assert "1000.000 мм²" in dialog.details.text()
    assert "осталось 1" in dialog.details.text()
    assert dialog.items_by_index[0].childItems()
    dialog.translate_selection(-10, 0)
    assert dialog.apply_button.isEnabled()
    assert not dialog.items_by_index[0].childItems()
    dialog.close()


def test_disabled_flip_can_be_reversed():
    from gui.manual_layer_dialog import ManualLayerDialog
    from models.manual_layer import ManualPlacement
    from tests.test_manual_layer import layer
    from optimization.polygonal import _poses

    app = QApplication.instance() or QApplication([])
    shape = box(0, 0, 40, 20).difference(box(20, 10, 50, 30))
    assert not any(p.flipped for _, p in _poses(shape, False))
    model = layer(shape, [ManualPlacement(0, 0, flipped=True)])
    model.bundle.mirror_enabled = False
    dialog = ManualLayerDialog(model)
    dialog.select_all()
    assert not dialog.apply_button.isEnabled()
    dialog.flip_button.click()
    assert dialog.apply_button.isEnabled() and not dialog.flip_button.isEnabled()
    dialog.close()


@pytest.mark.parametrize("mixed", [False, True])
def test_lower_edit_identifies_upper_layer_without_leaving_current_layer(mixed):
    from gui.manual_layer_dialog import ManualLayerDialog
    from models.manual_layer import ManualLayer, ManualPlacement

    app = QApplication.instance() or QApplication([])
    project = Project(order=[item(100, 100, 100, 2)])
    project.optimization.minimum_support_percent = 93
    if mixed:
        dialog = MixedDialog(project, [])
        dialog.repeat.setChecked(False)
        dialog.apply_placement(Piece(0, 0), None)
        dialog.copy_to(dialog.layer.z + 100)
        dialog.level.setCurrentIndex(0)
    else:
        levels = [[ManualPlacement(0, 0)] for _ in range(2)]
        dialog = ManualLayerDialog(ManualLayer(box(0, 0, 100, 100), project.pallet,
                                   project.order[0].bundle, levels[0], levels=levels,
                                   optimization=project.optimization))
    first = dialog.layer.z
    dialog.select_all()
    dialog.translate_selection(10, 0)
    assert not dialog.warning.isHidden() and not dialog.apply_button.isEnabled()
    assert "Слой 2 (244 мм), пачка № 1" in dialog.warning.text()
    assert "90.00%" in dialog.warning.text() and "93%" in dialog.warning.text()
    dialog.translate_selection(90, 0)
    assert "нет опоры" in dialog.warning.text() and dialog.layer.z == first
    dialog.duplicate()
    assert "Слой 2" in dialog.warning.text()
    dialog.undo_button.click()
    dialog.undo_button.click()
    assert dialog.warning.isHidden() and dialog.apply_button.isEnabled()
    dialog.close()
