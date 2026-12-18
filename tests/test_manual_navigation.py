from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shapely import box

from gui.manual_layer_dialog import ManualLayerDialog
from models.manual_layer import ManualPlacement
from tests.test_manual_layer import layer


def test_zoom_anchor_pan_reset_and_drag_preview():
    app = QApplication.instance() or QApplication([])
    model = layer(box(0, 0, 20, 10), [ManualPlacement(10, 10), ManualPlacement(50, 50)])
    dialog = ManualLayerDialog(model)
    dialog.show()
    app.processEvents()
    view = dialog.view
    canvas = view.viewport()
    initial = view.transform().m11()
    at = view.mapFromScene(QPointF(35, -45))
    before = view.mapToScene(at)
    wheel = QWheelEvent(QPointF(at), QPointF(canvas.mapToGlobal(at)), QPoint(), QPoint(0, 240),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.ScrollUpdate, False)
    app.sendEvent(canvas, wheel)
    assert view.transform().m11() > initial
    assert (view.mapFromScene(before) - at).manhattanLength() <= 4
    QTest.mousePress(canvas, Qt.MouseButton.MiddleButton, pos=at)
    end = at + QPoint(40, 20)
    QTest.mouseMove(canvas, end)
    QTest.mouseRelease(canvas, Qt.MouseButton.MiddleButton, pos=end)
    assert (view.mapFromScene(before) - end).manhattanLength() <= 4
    QTest.keyClick(view, Qt.Key.Key_Home)
    assert abs(view.transform().m11() - initial) < 1e-6
    start = view.mapFromScene(QPointF(15, -15))
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    stationary = dialog.items_by_index[1]
    QTest.mouseMove(canvas, start + QPoint(45, 0))
    assert dialog.items_by_index[1] is stationary
    assert dialog.items_by_index[0].pos().x() > 0
    assert model.placements[0].x_mm == 10
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=start)
    assert dialog.items_by_index[0].pos().isNull()
    dialog.close()


def test_rotate_flip_duplicate_and_undo():
    app = QApplication.instance() or QApplication([])
    model = layer(box(0, 0, 20, 10).difference(box(10, 5, 25, 12)), [ManualPlacement(10, 10)])
    dialog = ManualLayerDialog(model)
    dialog.show()
    app.processEvents()
    dialog.selected = 0
    dialog.redraw()
    profiles = []
    for _ in range(4):
        profiles.append(model.profile(model.placements[0]).wkt)
        QTest.keyClick(dialog.view, Qt.Key.Key_R)
    assert len(set(profiles)) == 4
    assert model.placements == [ManualPlacement(10, 10)]
    QTest.keyClick(dialog.view, Qt.Key.Key_R, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClick(dialog.view, Qt.Key.Key_F)
    assert model.placements[0] == ManualPlacement(15, 5, True, True, True)
    dialog.duplicate()
    assert dialog.pending == model.placements[0]
    QTest.keyClick(dialog.view, Qt.Key.Key_Escape)
    assert dialog.isVisible() and dialog.pending is None
    QTest.keyClick(dialog.view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert not model.placements[0].flipped
    QTest.keyClick(dialog.view, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert model.placements[0].flipped
    dialog.undo_button.click()
    dialog.rotate()
    assert not dialog.redo_button.isEnabled()
    model.bundle.mirror_enabled = False
    dialog.redraw()
    assert not dialog.flip_button.isEnabled()
    dialog.close()


def test_history_returns_to_modified_level():
    from gui.mixed_manual import MixedDialog
    from models.mixed_manual import Piece
    from models.project import Project
    from tests.test_mixed import item
    app = QApplication.instance() or QApplication([])
    dialog = MixedDialog(Project(order=[item(100, 100, 100, 2)]), [])
    dialog.apply_placement(Piece(0, 0), None)
    dialog.level.setCurrentIndex(1)
    dialog.apply_placement(Piece(0, 0), None)
    z = dialog.layer.z
    dialog.level.setCurrentIndex(0)
    dialog.undo_button.click()
    assert dialog.layer.z == z and not dialog.layer.placements
    dialog.undo_button.click()
    assert not dialog.layer.positions()
    dialog.redo_button.click()
    dialog.redo_button.click()
    assert len(dialog.layer.positions()) == 2 and dialog.layer.z == z
    dialog.close()


def test_shift_toggle_ctrl_arrows_and_exact_group_coordinates():
    app = QApplication.instance() or QApplication([])
    model = layer(box(0, 0, 10, 10), [ManualPlacement(10, 10), ManualPlacement(50, 50)])
    dialog = ManualLayerDialog(model)
    dialog.show()
    app.processEvents()
    view = dialog.view
    canvas = view.viewport()
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(15, -15)))
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier,
                     view.mapFromScene(QPointF(55, -55)))
    assert dialog.selection == {0, 1}
    dialog.step.setValue(.125)
    QTest.keyClick(view, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(view, Qt.Key.Key_Up)
    assert model.placements == [ManualPlacement(11.25, 10.125), ManualPlacement(51.25, 50.125)]
    dialog.x_field.setValue(12.375)
    dialog.move_button.click()
    dialog.relative.setChecked(True)
    dialog.y_field.setValue(5.5)
    dialog.move_button.click()
    assert model.placements == [ManualPlacement(12.375, 15.625), ManualPlacement(52.375, 55.625)]
    dialog.undo_button.click()
    assert dialog.selection == {0, 1}
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier,
                     view.mapFromScene(QPointF(55, -55)))
    assert dialog.selection == {0}
    dialog.close()


def test_frame_group_turn_copy_and_repeat():
    app = QApplication.instance() or QApplication([])
    initial = [ManualPlacement(x, 20) for x in (10, 30, 75)]
    model = layer(box(0, 0, 10, 10), initial)
    dialog = ManualLayerDialog(model)
    dialog.show()
    app.processEvents()
    view = dialog.view
    canvas = view.viewport()
    start = view.mapFromScene(QPointF(5, -35))
    end = view.mapFromScene(QPointF(45, -15))
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas, end)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
    assert dialog.selection == {0, 1}
    dialog.rotate()
    assert model.placements[:2] == [ManualPlacement(20, 10, True), ManualPlacement(20, 30, True)]
    dialog.rotate(-1)
    assert model.placements == initial
    dialog.duplicate()
    dialog.place(50, 50)
    assert model.placements[3:] == [ManualPlacement(50, 50), ManualPlacement(70, 50)]
    dialog.copy_block([(0, 10), (0, 20)])
    assert len(model.placements) == 9
    dialog.undo_button.click()
    assert len(model.placements) == 5
    QTest.keyClick(view, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    assert len(dialog.selection) == 5
    dialog.close()


def test_copy_levels_keeps_source_and_restores_target():
    from gui.mixed_manual import MixedDialog
    from models.mixed_manual import Piece
    from models.project import Project
    from tests.test_mixed import item
    app = QApplication.instance() or QApplication([])
    mixed = MixedDialog(Project(order=[item(10, 10, 100, 2)]), [])
    mixed.repeat.setChecked(False)
    mixed.apply_placement(Piece(0, 0), None)
    mixed.copy_to(mixed.layer.z + 100)
    assert len(mixed.layer.positions()) == 2 and mixed.apply_button.isEnabled()
    mixed.undo_button.click()
    assert len(mixed.layer.positions()) == 1
    mixed.close()
    model = layer(box(0, 0, 10, 10), [ManualPlacement(0, 0)])
    single = ManualLayerDialog(model)
    single.split_button.click()
    assert model.layer_sizes == (1, 1, 1)
    single.single_level.setCurrentIndex(2)
    single.select_all()
    single.remove()
    assert model.layer_sizes == (1, 1)
    single.single_level.setCurrentIndex(1)
    single.copy_above.click()
    assert model.layer_sizes == (1, 1, 1)
    single.close()


def test_switching_between_template_and_levels_is_reversible():
    app = QApplication.instance() or QApplication([])
    model = layer(box(0, 0, 10, 10), [ManualPlacement(0, 0)])
    dialog = ManualLayerDialog(model)
    dialog.split_levels()
    dialog.single_level.setCurrentIndex(1)
    dialog.select_all()
    dialog.translate_selection(5, 0)
    dialog.use_single_template()
    assert not model.independent and model.placements[0].x_mm == 5
    dialog.undo_button.click()
    assert model.independent and model.z == 1
    assert [level[0].x_mm for level in model.groups] == [0, 5, 0]
    dialog.undo_button.click()
    dialog.undo_button.click()
    assert not model.independent and model.placements == [ManualPlacement(0, 0)]
    dialog.close()
