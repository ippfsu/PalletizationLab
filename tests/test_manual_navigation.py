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
