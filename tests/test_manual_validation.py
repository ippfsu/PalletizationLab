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
    assert not dialog.result() and "пересекаются" in dialog.status.text()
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
