import pytest
from shapely import Polygon, affinity, box
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication

from geometry.manual_contact import first_contact
from geometry.manual_validation import collision_zone
from gui.manual_layer_dialog import ManualLayerDialog
from models.manual_layer import ManualPlacement
from tests.test_manual_layer import layer


@pytest.mark.parametrize("dx,dy", [(1, 0), (0, 1), (-1, 0), (0, -1)])
def test_stop_at_first_obstacle_and_slide(dx, dy):
    envelope = box(-100, -100, 100, 100)
    moving = box(-5, -5, 5, 5)
    side = affinity.translate(moving, dy*10, dx*10)
    near = affinity.translate(moving, dx*25, dy*25)
    far = affinity.translate(moving, dx*50, dy*50)
    assert first_contact(moving, [far, near, side], envelope, dx, dy) == 15
    assert first_contact(moving, [side], envelope, dx, dy) == 95


def test_cutout_and_closed_hole():
    moving = box(0, 20, 10, 30)
    envelope = box(0, 0, 100, 100)
    notch = box(20, 0, 70, 50).difference(box(15, 10, 60, 40))
    assert first_contact(moving, [notch], envelope, 1, 0) == 50
    assert first_contact(moving, [collision_zone(notch, True)], envelope, 1, 0) == 10
    ring = box(20, 0, 70, 50).difference(box(30, 10, 60, 40))
    assert first_contact(moving, [collision_zone(ring)], envelope, 1, 0) == 10


def test_slope_and_thin_obstacle():
    moving = box(0, 10, 10, 20)
    envelope = box(0, 0, 100, 100)
    slope = Polygon([(20, 0), (70, 0), (70, 100)])
    assert first_contact(moving, [slope], envelope, 1, 0) == pytest.approx(15)
    assert first_contact(moving, [box(19.3333, 0, 19.3334, 50)], envelope, 1, 0) == pytest.approx(9.3333)


def test_group_contact_undo_and_free_movement():
    app = QApplication.instance() or QApplication([])
    model = layer(box(0, 0, 10, 10), [ManualPlacement(x, 0) for x in (0, 20, 56)])
    dialog = ManualLayerDialog(model)
    dialog.selection = {0, 1}
    dialog.redraw()
    dialog.to_contact(1, 0)
    assert [p.x_mm for p in model.placements] == [26, 46, 56]
    dialog.undo_button.click()
    assert [p.x_mm for p in model.placements] == [0, 20, 56]
    free = ManualPlacement(.003, 40)
    assert dialog.snap(free, modifiers=Qt.KeyboardModifier.AltModifier) == free
    assert dialog.snap(free).x_mm == 0
    dialog.close()


@pytest.mark.parametrize("axis", ["x", "y"])
def test_group_snap_respects_inset_of_outermost_piece(axis):
    app = QApplication.instance() or QApplication([])

    def piece(a, b):
        return ManualPlacement(a, b) if axis == "x" else ManualPlacement(b, a)

    model = layer(box(0, 0, 20, 20), [piece(60, 10), piece(60.5, 50)], overhang=-5)
    dialog = ManualLayerDialog(model)
    dialog.select_all()
    dialog.view.resetTransform()
    # The leading piece is close to 75, but the second extends 0.5 mm further.
    delta = QPointF(14.5, 4.5) if axis == "x" else QPointF(-4.5, -14.5)
    dialog.finish_move(delta)
    assert model.placements == [piece(74.5, 5), piece(75, 45)]
    assert not dialog.report.errors
    dialog.undo_button.click()
    assert model.placements == [piece(60, 10), piece(60.5, 50)]
    dialog.close()
