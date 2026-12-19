"""Wheel input and small work areas with the production Qt style."""
import os
import subprocess
import sys

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shapely import box

from gui.manual_layer_dialog import ManualLayerDialog, ToolRow
from gui.mixed_manual import MixedDialog
from gui.styles import APP_STYLE
from models.manual_layer import ManualPlacement
from models.mixed_manual import Piece
from models.project import Project
from tests.test_manual_layer import layer
from tests.test_mixed import item


def wheel(widget, delta=-120):
    at = widget.rect().center()
    event = QWheelEvent(QPointF(at), QPointF(widget.mapToGlobal(at)), QPoint(), QPoint(0, delta),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.ScrollUpdate, False)
    QApplication.sendEvent(widget, event)
    QApplication.processEvents()


def test_scroll_preserves_exact_order_and_truck(monkeypatch):
    from main import MainWindow
    from tests.test_manual_workspace import wait_for_calculation

    app = QApplication.instance() or QApplication([])
    monkeypatch.setitem(sys.modules, "pyvistaqt", None)
    window = MainWindow()
    window.pallet_page.box_quantity.setValue(23)
    page = window.mixed_page
    page.add()
    page.table.cellWidget(0, 7).setValue(1)
    page.calculate()
    wait_for_calculation(window)
    row = page.rows[0]
    truck = window.truck_page
    truck.calculate.click()
    wait_for_calculation(window)
    assert "Загружено коробок: 23" in truck.summary.text()
    for col in (3, 7, 8, 9):
        field = page.table.cellWidget(0, col)
        value = field.value()
        wheel(field, 120)
        assert field.value() == value
    assert row.quantity == 2 and row.box_quantity == 23 and page.pallets and truck.loaded_pallet
    assert "Загружено коробок: 23" in truck.summary.text()
    page.table.cellWidget(0, 3).stepUp()
    assert row.quantity == 3 and row.boxes_for(3) == 60 and not page.pallets
    window.close()


@pytest.mark.parametrize("scale", ["1.25", "1.5"])
def test_scaled_editors(scale):
    # Qt reads the scale before constructing the single application instance.
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=scale)
    subprocess.run([sys.executable, "-m", "tests.test_manual_scaling"], env=env, check=True, timeout=30)


def check_editors():
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLE)
    single = ManualLayerDialog(layer(box(0, 0, 20, 10), [ManualPlacement(10, 10)]))
    single.split_button.click()
    row = item(420, 286, 200, 360)
    row.name = "Длинное название позиции " * 8
    mixed = MixedDialog(Project(order=[row, item(360, 252, 200, 400)]), [])
    mixed.apply_placement(Piece(0, 0), None)
    assert row.name in mixed.types.toolTip()
    for dialog, selectors in ((single, [single.single_level]), (mixed, [mixed.types, mixed.level])):
        dialog.select_all()
        dialog.resize(1092, 550)
        dialog.show()
        app.processEvents()
        assert dialog.width() <= 1092 and dialog.height() <= 550
        layout = dialog.editor_layout
        assert dialog.editor_scroll.horizontalScrollBar().maximum() == 0, (
            type(dialog).__name__, dialog.editor_scroll.viewport().width(),
            [layout.itemAt(i).minimumSize().width() for i in range(layout.count())])
        for i in range(layout.count()):
            row_layout = layout.itemAt(i)
            if isinstance(row_layout, ToolRow):
                rect = row_layout.geometry()
                assert rect.contains(row_layout.first.geometry())
                assert rect.contains(row_layout.second.geometry())
                assert not row_layout.first.geometry().intersects(row_layout.second.geometry())
        assert dialog.devicePixelRatioF() == pytest.approx(float(os.environ["QT_SCALE_FACTOR"]))
        for field in (dialog.x_field, dialog.y_field, dialog.step):
            value = field.value()
            wheel(field)
            assert field.value() == value
        for selector in selectors:
            assert selector.count() > 1
            wheel(selector)
            assert selector.currentIndex() == 0
        view = dialog.view
        start = view.transform().m11()
        wheel(view.viewport(), 120)
        assert view.transform().m11() > start
        dialog.resize(1092, 450)
        app.processEvents()
        bar = dialog.editor_scroll.verticalScrollBar()
        assert bar.maximum() > 0
        bar.setValue(bar.maximum())
        QTest.keyClick(view, Qt.Key.Key_Home)
        app.processEvents()
        assert view.visibleRegion().boundingRect().height() == view.height()
        bar.setValue(bar.maximum())
        dialog.translate_selection(-100, 0)
        app.processEvents()
        assert not dialog.apply_button.isEnabled()
        for widget in (dialog.warning, dialog.apply_button):
            assert widget.isVisible() and widget.visibleRegion().boundingRect() == widget.rect()
        dialog.locate.click()
        app.processEvents()
        assert view.visibleRegion().boundingRect().height() == view.height()
        dialog.undo_button.click()
        assert dialog.apply_button.isEnabled()
        dialog.resize(1280, 900)
        app.processEvents()
        assert bar.maximum() == 0 and view.height() > view.minimumHeight()
        dialog.close()


if __name__ == "__main__":
    check_editors()
