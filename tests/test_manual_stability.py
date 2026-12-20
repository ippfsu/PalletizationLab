"""View invariants during editing, including edits beyond the original scene."""
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shapely import box

from gui.manual_layer_dialog import ManualLayerDialog
from gui.mixed_manual import MixedDialog
from models.manual_layer import ManualPlacement
from models.mixed_manual import Piece
from models.project import Project
from tests.test_manual_layer import layer
from tests.test_mixed import item


@pytest.mark.parametrize("mixed", [False, True])
@pytest.mark.parametrize("zoomed", [False, True])
def test_edit_preserves_view_and_existing_items(mixed, zoomed):
    app = QApplication.instance() or QApplication([])
    if mixed:
        dialog = MixedDialog(Project(order=[item(20, 10, 100, 8)]), [])
        dialog.repeat.setChecked(False)
        for x in (10, 50):
            dialog.apply_placement(Piece(x, 10), None)
        dialog.selected = None
    else:
        dialog = ManualLayerDialog(layer(box(0, 0, 20, 10), [ManualPlacement(x, 10) for x in (10, 50)]))
    dialog.show()
    view = dialog.view
    canvas = view.viewport()

    def camera():
        app.processEvents()
        return canvas.mapTo(dialog, QPoint()), canvas.size(), view.viewportTransform()

    initial = camera()
    if zoomed:
        at = canvas.rect().center()
        wheel = QWheelEvent(QPointF(at), QPointF(canvas.mapToGlobal(at)), QPoint(), QPoint(0, 960),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.ScrollUpdate, False)
        app.sendEvent(canvas, wheel)
        QTest.mousePress(canvas, Qt.MouseButton.MiddleButton, pos=at)
        QTest.mouseMove(canvas, at + QPoint(40, 20))
        QTest.mouseRelease(canvas, Qt.MouseButton.MiddleButton, pos=at + QPoint(40, 20))
        assert camera() != initial
    expected = camera()
    stationary = dialog.items_by_index[1]
    first = dialog.items_by_index[0]
    tree = dialog.spatial_index
    dialog.selected = 0
    dialog.redraw()
    assert dialog.spatial_index is tree and dialog.items_by_index[0] is first
    assert camera() == expected
    dialog.rotate()
    assert camera() == expected
    dialog.translate_selection(30000, 0)
    assert not dialog.warning.isHidden()
    assert camera() == expected
    assert dialog.items_by_index[1] is stationary
    dialog.undo_button.click()
    assert dialog.warning.isHidden() and camera() == expected
    dialog.redo_button.click()
    assert camera() == expected
    dialog.remove()
    assert camera() == expected
    dialog.undo_button.click()
    assert camera() == expected
    if mixed:
        dialog.repeat.setChecked(True)
        assert camera() == expected
        dialog.repeat_note.setText("Длинное сообщение " * 80)
        assert camera() == expected
        dialog.level.setCurrentIndex(1)
        assert camera() == expected
        dialog.level.setCurrentIndex(0)
    else:
        dialog.split_button.click()
        assert camera() == expected
        dialog.single_level.setCurrentIndex(1)
        assert camera() == expected
    view.fit_content()
    assert view.transform().m11() < initial[2].m11()
    assert canvas.rect().contains(view.mapFromScene(QPointF(30020, -10)))
    dialog.close()


def test_cancel_preview_and_resize_preserve_manual_view():
    app = QApplication.instance() or QApplication([])
    dialog = ManualLayerDialog(layer(box(0, 0, 20, 10), [ManualPlacement(10, 10)]))
    dialog.show()
    app.processEvents()
    view = dialog.view
    dialog.select_all()
    view.drag_origin = QPoint(20, 20)
    dialog.preview_move(QPointF(15, 0))
    assert not dialog.items_by_index[0].pos().isNull()
    QTest.keyClick(view, Qt.Key.Key_Escape)
    assert dialog.items_by_index[0].pos().isNull()
    assert not any(guide.isVisible() for guide in dialog.guides)
    dialog.translate_selection(500, 0)
    zoom = view.transform().m11()
    dialog.locate.click()
    before = view.mapToScene(view.viewport().rect().center())
    dialog.resize(dialog.width()+100, dialog.height()+80)
    app.processEvents()
    after = view.mapToScene(view.viewport().rect().center())
    assert view.transform().m11() == zoom
    assert (after-before).manhattanLength()*zoom <= 3
    dialog.close()
