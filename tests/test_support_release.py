from dataclasses import replace

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QMessageBox

from gui.pdf_export import documents
from gui.support_confirmation import confirm_release, issues
from main import MainWindow
from optimization.mixed import Placement
from reports.steps import support_issue
from tests.test_defaults_export import app
from tests.test_manual_workspace import wait_for_calculation
from tests.test_mixed import item
from tests.test_steps import sample


@pytest.fixture
def window(app, monkeypatch):
    w = MainWindow()
    project = w.project
    project.order = [item(100, 100, 100, 3), item(20, 20, 100, 3)]
    page = w.mixed_page
    page.load()
    project.optimization.minimum_support_percent = 95
    pallets = [[Placement(0, 0, 0, 144, False), Placement(1, x, 40, 244, False)]
               for x in (40, 90, 90)]
    page.run_layout(project, lambda *, control: (pallets, [0, 0]))
    wait_for_calculation(w)
    image = QImage(80, 60, QImage.Format_RGB32)
    image.fill(0xff99ddff)
    monkeypatch.setattr("gui.pallet_export._picture", lambda _: image)
    yield w
    w.close()


def test_release_confirmation_and_navigation(window, monkeypatch):
    page = window.mixed_page
    assert "Требуется согласование" in window.truck_page.source.text()
    assert issues(window, "batch") == [(2, 50, 244), (3, 50, 244)]
    calls = []

    def choose(box):
        calls.append(box.informativeText())
        assert box.defaultButton().text() == "Отмена"
        next(b for b in box.buttons() if b.text().startswith(choice)).click()

    monkeypatch.setattr(QMessageBox, "exec", choose)
    assert confirm_release(window, "mixed") and not calls
    choice = "Отмена"
    assert not confirm_release(window, "batch")
    assert len(calls) == 1 and "№ 2" in calls[0] and "№ 3" in calls[0]
    choice = "Перейти"
    assert not confirm_release(window, "batch")
    wait_for_calculation(window)
    assert window.tabs.currentWidget() is page
    assert page.shown == 2 and page.view.layer_selector.value() == 2
    choice = "Экспортировать"
    assert confirm_release(window, "mixed_set")
    assert window.project.optimization.minimum_support_percent == 95


def test_preview_and_truck_include_warning(window):
    page = window.mixed_page
    page.select(2)
    wait_for_calculation(window)
    docs = list(documents(window, "mixed_set"))
    assert len(docs) == 3
    for doc in docs:
        assert "50.00 %" in doc.footer and "95 %" in doc.footer
        assert "Требуется согласование" in doc.footer
        assert not doc.image(0).isNull()
    window.truck_page.calculate.click()
    wait_for_calculation(window)
    assert "Требуется согласование" in next(documents(window, "truck")).footer


@pytest.mark.parametrize("x,z", [(100, 244), (90, 200), (1200, 244), (90, 1800)])
def test_hard_errors_cannot_be_confirmed(x, z):
    data, project = sample()
    a, b = data.positions
    with pytest.raises(ValueError):
        support_issue(replace(data, positions=(a, replace(b, x=x, z=z))), project)


def test_pdf_and_print_cancel_before_output(window, monkeypatch):
    from gui.pdf_export import export_dialog
    from gui.preview import Preview
    from reports.printing import page_list

    window.mixed_page.select(2)
    wait_for_calculation(window)
    prompts = []

    def cancel(box):
        prompts.append([button.text() for button in box.buttons()])
        box.defaultButton().click()

    monkeypatch.setattr(QMessageBox, "exec", cancel)
    monkeypatch.setattr("gui.pdf_export.QFileDialog", lambda *_: pytest.fail("Запрошен путь"))
    monkeypatch.setattr("gui.preview.QPrinter", lambda *_: pytest.fail("Началась печать"))
    export_dialog(window, "mixed_set", "Проверка")
    dialog = Preview(window, "Проверка", page_list(documents(window, "mixed_set")), kind="mixed_set")
    assert len(prompts) == 1
    dialog.print_dialog()
    dialog.close()
    assert len(prompts) == 2
    assert "Экспортировать с предупреждением" in prompts[0]
    assert "Печатать с предупреждением" in prompts[1]


def test_batch_release_once_for_both_formats(window, monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    from gui.batch import batch_dialog
    from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog

    calls = []

    def approve(box):
        calls.append(box.informativeText())
        next(b for b in box.buttons() if b.text().startswith("Экспортировать")).click()

    def accept(dialog):
        for check in dialog.findChildren(QCheckBox):
            if check.isEnabled():
                check.setChecked(True)
        for combo in dialog.findChildren(QComboBox):
            if combo.count() == 3:
                combo.setCurrentIndex(2)
        return QDialog.Accepted

    monkeypatch.setattr("pyvista.Plotter", MagicMock())
    monkeypatch.setattr("gui.batch.render_pallet", lambda *_: QImage(80, 60, QImage.Format_RGB32))
    monkeypatch.setattr(QDialog, "exec", accept)
    monkeypatch.setattr(QMessageBox, "exec", approve)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args)))
    monkeypatch.setattr("gui.batch.QFileDialog.getExistingDirectory", lambda *_: str(tmp_path))
    batch_dialog(window)
    assert len(calls) == 1 and "№ 2" in calls[0] and "№ 3" in calls[0]
    assert len(list(tmp_path.rglob("*.pdf"))) == 2
    assert len(list(tmp_path.rglob("*.png"))) >= 6


def test_forbidden_flip_is_not_a_support_warning():
    data, project = sample()
    a, b = data.positions
    with pytest.raises(ValueError, match="Запрещён переворот"):
        support_issue(replace(data, positions=(a, replace(b, flipped=True, x=90))), project)


def test_confirmed_print_to_virtual_printer(window, tmp_path, monkeypatch):
    from PySide6.QtPrintSupport import QPrinter
    from PySide6.QtWidgets import QDialog
    from gui.preview import Preview
    from reports.printing import page_list

    window.mixed_page.select(2)
    wait_for_calculation(window)
    path = tmp_path / "steps.pdf"

    def approve(box):
        next(b for b in box.buttons() if b.text().startswith("Печатать")).click()

    def virtual(dialog):
        printer = dialog.printer()
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(str(path))
        return QDialog.Accepted

    monkeypatch.setattr(QMessageBox, "exec", approve)
    monkeypatch.setattr("gui.preview.QPrintDialog.exec", virtual)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args)))
    dialog = Preview(window, "Шаги", page_list(documents(window, "steps")), kind="steps")
    dialog.print_dialog()
    dialog.close()
    assert path.read_bytes().startswith(b"%PDF")
