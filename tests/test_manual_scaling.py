"""Wheel input and small work areas with the production Qt style."""
import os
import subprocess
import sys

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox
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


@pytest.mark.parametrize("scale", ["1", "1.25", "1.5"])
def test_scaled_editors(scale):
    # Qt reads the scale before constructing the single application instance.
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=scale)
    subprocess.run([sys.executable, "-m", "tests.test_manual_scaling"], env=env, check=True, timeout=30)


def check_short_window(dialog):
    dialog.resize(760, 360)
    QApplication.processEvents()
    assert dialog.height() <= 360
    cancel = dialog.actions.button(QDialogButtonBox.StandardButton.Cancel)
    bar = dialog.editor_scroll.verticalScrollBar()
    assert bar.maximum() > 0
    for position in (0, bar.maximum()):
        bar.setValue(position)
        QApplication.processEvents()
        for button in (dialog.apply_button, cancel):
            assert button.visibleRegion().boundingRect() == button.rect()
            assert button.width() >= button.sizeHint().width()
            center = button.mapTo(dialog, button.rect().center())
            assert dialog.childAt(center) is button


def click_action(dialog, button):
    center = button.mapTo(dialog, button.rect().center())
    QTest.mouseClick(dialog.windowHandle(), Qt.MouseButton.LeftButton, pos=center)
    QApplication.processEvents()


def check_keyboard_navigation(dialog, selectors, *, invalid=False):
    cancel = dialog.actions.button(QDialogButtonBox.StandardButton.Cancel)
    required = {cancel, dialog.view, dialog.x_field, dialog.y_field, dialog.step, *selectors}
    zoom = dialog.view.transform().m11()
    start = cancel if invalid else dialog.apply_button
    if invalid:
        required.update((dialog.locate, dialog.undo_button))
    start.setFocus()
    QApplication.processEvents()
    for modifier in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
        seen = set()
        while True:
            widget = QApplication.focusWidget()
            assert widget is not None and dialog.isAncestorOf(widget)
            if widget in seen:
                assert widget is start
                break
            seen.add(widget)
            expected = widget.rect()
            if dialog.editor_scroll.widget().isAncestorOf(widget):
                expected.setSize(expected.size().boundedTo(dialog.editor_scroll.viewport().size()))
            visible = widget.visibleRegion().boundingRect()
            assert visible == expected, (type(dialog).__name__, modifier, widget, visible, expected)
            QTest.keyClick(widget, Qt.Key.Key_Tab, modifier)
            QApplication.processEvents()
        assert required <= seen
        assert (dialog.apply_button in seen) == (not invalid)
        assert dialog.apply_button.isEnabled() == (not invalid)
        if invalid:
            assert dialog.warning.isVisible() and dialog.warning.text()
        assert dialog.view.transform().m11() == zoom


def check_level_switch(dialog, selector):
    zoom = dialog.view.transform().m11()
    selector.setFocus()
    QApplication.processEvents()
    scroll = dialog.editor_scroll
    for key, index in ((Qt.Key.Key_Down, 1), (Qt.Key.Key_Up, 0)):
        for bar in (scroll.verticalScrollBar(), scroll.horizontalScrollBar()):
            bar.setValue(bar.maximum())
        QTest.keyClick(selector, key)
        QApplication.processEvents()
        assert selector.currentIndex() == index
        expected_z = selector.itemData(index) if isinstance(dialog, MixedDialog) else index
        assert dialog.layer.z == expected_z
        assert QApplication.focusWidget() is selector
        assert selector.visibleRegion().boundingRect() == selector.rect()
        assert dialog.view.transform().m11() == zoom


def tab_to(target, modifier):
    seen = set()
    while QApplication.focusWidget() is not target:
        current = QApplication.focusWidget()
        assert current is not None and current not in seen
        seen.add(current)
        QTest.keyClick(current, Qt.Key.Key_Tab, modifier)
        QApplication.processEvents()
    assert target.visibleRegion().boundingRect() == target.rect()


def check_error_navigation(dialog, selector):
    view = dialog.view
    wheel(view.viewport(), 120)
    zoom = view.transform().m11()
    tab_to(selector, Qt.KeyboardModifier.NoModifier)
    for modifier in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
        QTest.keyClick(selector, Qt.Key.Key_Down)
        QApplication.processEvents()
        assert selector.currentIndex() == 1
        tab_to(dialog.locate, modifier)
        QTest.keyClick(dialog.locate, Qt.Key.Key_Space)
        QApplication.processEvents()
        assert QApplication.focusWidget() is dialog.locate
        assert selector.currentIndex() == 0
        assert (dialog.report_z, dialog.selected) in dialog.report.invalid
        item = dialog.items_by_index[dialog.selected]
        center = view.mapFromScene(item.sceneBoundingRect().center())
        assert view.viewport().visibleRegion().contains(center)
        assert not dialog.apply_button.isEnabled()
        tab_to(selector, modifier)
        assert selector.currentIndex() == 0
        assert view.transform().m11() == zoom


def check_error_cycle():
    single = ManualLayerDialog(layer(box(0, 0, 20, 10),
                                     [ManualPlacement(10, 10), ManualPlacement(10, 40)], height=544))
    single.split_button.click()
    mixed = MixedDialog(Project(order=[item(300, 200, 200, 4)]), [])
    mixed.repeat.setChecked(False)
    mixed.apply_placement(Piece(10, 10), None)
    mixed.apply_placement(Piece(10, 400), None)
    mixed.select_all()
    mixed.copy_to(mixed.layer.z + 200)
    for dialog, selector in ((single, single.single_level), (mixed, mixed.level)):
        dialog.resize(760, 360)
        dialog.show()
        QApplication.processEvents()
        levels = []
        for index in (0, 1):
            selector.setCurrentIndex(index)
            levels.append(dialog.report_z)
            dialog.select_all()
            dialog.translate_selection(-100, 0)
        selector.setCurrentIndex(0)
        QApplication.processEvents()
        assert levels == [144, 344]
        wheel(dialog.view.viewport(), 120)
        zoom = dialog.view.transform().m11()
        dialog.locate.setFocus()
        errors = [(0, 0), (0, 1), (1, 0), (1, 1)]
        remaining = errors.copy()
        while remaining:
            assert dialog.report.invalid == {(levels[i], j) for i, j in remaining}
            assert dialog.locate.isEnabled() and not dialog.apply_button.isEnabled()
            assert dialog.warning.isVisible() and dialog.warning.text()
            assert dialog.apply_button.toolTip() == dialog.warning.text()
            first_level, first_piece = remaining[0]
            assert f"({levels[first_level]:g} мм, пачка № {first_piece+1})" in dialog.warning.text()
            # One extra activation wraps to the first error, which we then correct.
            for i, j in remaining + remaining[:1]:
                QTest.keyClick(dialog.locate, Qt.Key.Key_Space)
                QApplication.processEvents()
                assert QApplication.focusWidget() is dialog.locate
                assert (selector.currentIndex(), dialog.selected) == (i, j)
                assert dialog.report_z == levels[i]
                view = dialog.view
                center = view.mapFromScene(dialog.items_by_index[j].sceneBoundingRect().center())
                assert view.viewport().visibleRegion().contains(center)
                assert view.transform().m11() == zoom
            dialog.translate_selection(100, 0)
            QApplication.processEvents()
            remaining.pop(0)
            assert dialog.invalid == {j for i, j in remaining if i == selector.currentIndex()}
        assert not dialog.report.invalid
        assert not dialog.warning.text() and not dialog.apply_button.toolTip()
        assert not dialog.locate.isEnabled() and dialog.apply_button.isEnabled()
        # Navigation between edits must not change the selection saved for redo.
        dialog.view.setFocus()
        for key, steps in ((Qt.Key.Key_Z, reversed(range(len(errors)))),
                           (Qt.Key.Key_Y, range(len(errors)))):
            for step in steps:
                QTest.keyClick(dialog.view, key, Qt.KeyboardModifier.ControlModifier)
                QApplication.processEvents()
                i, j = errors[step]
                outstanding = errors[step + int(key == Qt.Key.Key_Y):]
                assert selector.currentIndex() == i and dialog.report_z == levels[i]
                assert dialog.selection == {j}, (type(dialog), key, step, dialog.selection)
                assert dialog.report.invalid == {(levels[k], n) for k, n in outstanding}
                assert dialog.invalid == {n for k, n in outstanding if k == i}
                assert dialog.locate.isEnabled() == bool(outstanding)
                assert dialog.apply_button.isEnabled() == (not outstanding)
                assert dialog.apply_button.toolTip() == dialog.warning.text()
                if outstanding:
                    k, n = outstanding[0]
                    assert f"({levels[k]:g} мм, пачка № {n+1})" in dialog.warning.text()
                else:
                    assert not dialog.warning.text()
                assert dialog.view.transform().m11() == zoom
        assert not dialog.redo_button.isEnabled()
        dialog.close()


def check_group_history():
    positions = [(10, 10), (10, 40), (10, 70)]
    single = ManualLayerDialog(layer(box(0, 0, 20, 10),
                                     [ManualPlacement(*p) for p in positions], height=544))
    single.split_button.click()
    single.single_level.setCurrentIndex(1)
    single.selection = {1, 2}
    single.remove()
    mixed = MixedDialog(Project(order=[item(300, 200, 200, 6)]), [])
    mixed.repeat.setChecked(False)
    for y in (10, 300, 600):
        mixed.apply_placement(Piece(10, y), None)
    mixed.selected = 0
    mixed.copy_to(mixed.layer.z + 200)

    for dialog, selector in ((single, single.single_level), (mixed, mixed.level)):
        dialog.resize(760, 360)
        dialog.show()
        QApplication.processEvents()
        original = list(dialog.layer.placements)
        assert len(original) == 1
        selector.setCurrentIndex(0)
        source = list(dialog.layer.placements)
        dialog.selection = {1, 2}
        dialog.redraw()
        if dialog is single:
            single.copy_above.click()
        else:
            mixed.copy_to(mixed.layer.z + 200)
        copied = original + source[1:]
        assert dialog.layer.placements == copied and dialog.selection == {1, 2}
        dialog.view.setFocus()
        QTest.keyClick(dialog.view, Qt.Key.Key_Delete)
        assert dialog.layer.placements == original and not dialog.selection

        # Each operation should return to the edited level despite navigation.
        for key, expected, selection in (
            (Qt.Key.Key_Z, copied, {1, 2}),
            (Qt.Key.Key_Z, original, set()),
            (Qt.Key.Key_Y, copied, {1, 2}),
            (Qt.Key.Key_Y, original, set()),
        ):
            selector.setCurrentIndex(0)
            assert dialog.layer.placements == source
            dialog.selected = 0
            dialog.redraw()
            QTest.keyClick(dialog.view, key, Qt.KeyboardModifier.ControlModifier)
            QApplication.processEvents()
            assert selector.currentIndex() == 1 and dialog.report_z == 344
            assert dialog.layer.placements == expected
            assert dialog.selection == selection
            assert not dialog.report.invalid
        assert not dialog.redo_button.isEnabled()
        dialog.close()


def check_editors():
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLE)
    check_error_cycle()
    check_group_history()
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
        check_short_window(dialog)
        check_keyboard_navigation(dialog, selectors, invalid=True)
        check_error_navigation(dialog, selectors[-1])
        check_level_switch(dialog, selectors[-1])
        dialog.select_all()
        click_action(dialog, dialog.apply_button)
        assert dialog.isVisible()
        dialog.resize(1092, 450)
        app.processEvents()
        dialog.locate.click()
        app.processEvents()
        assert view.visibleRegion().boundingRect().height() == view.height()
        QTest.keyClick(dialog, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        app.processEvents()
        assert dialog.apply_button.isEnabled()
        dialog.resize(1280, 900)
        app.processEvents()
        assert bar.maximum() == 0 and view.height() > view.minimumHeight()
        check_short_window(dialog)
        check_keyboard_navigation(dialog, selectors)
        # Reproduce horizontal overflow independently of platform font metrics.
        body = dialog.editor_scroll.widget()
        minimum = body.minimumWidth()
        body.setMinimumWidth(dialog.editor_scroll.viewport().width() + 80)
        app.processEvents()
        assert dialog.editor_scroll.horizontalScrollBar().maximum() > 0
        check_level_switch(dialog, selectors[-1])
        dialog.select_all()
        check_keyboard_navigation(dialog, selectors)
        body.setMinimumWidth(minimum)
        app.processEvents()
        click_action(dialog, dialog.apply_button)
        assert not dialog.isVisible() and dialog.result() == QDialog.DialogCode.Accepted
        dialog.show()
        check_short_window(dialog)
        click_action(dialog, dialog.actions.button(QDialogButtonBox.StandardButton.Cancel))
        assert not dialog.isVisible() and dialog.result() == QDialog.DialogCode.Rejected


if __name__ == "__main__":
    check_editors()
