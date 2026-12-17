import pytest
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPrintSupport import QPrinter, QPrintDialog

from gui.preview import Preview
from main import MainWindow
from reports.layout import Document
from reports.printing import page_list, print_pages, selected_numbers
from tests.test_defaults_export import app
from tests.test_manual_workspace import wait_for_calculation


def virtual_printer(path):
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(str(path))
    return printer


def test_preview_menu_and_cancel(app, monkeypatch):
    window = MainWindow()
    menu = window.preview_menu
    menu.aboutToShow.emit()
    actions = {a.data(): a for a in menu.actions() if not a.isSeparator()}
    assert len(actions) == 7 and not any(a.isEnabled() for a in actions.values())
    window.pallet_page.box_quantity.setValue(2753)
    window.calculate_pallet()
    wait_for_calculation(window)
    window.pallet_page.order_selector.setCurrentIndex(1)
    window.pallet_page.viewport.layer_selector.setValue(2)
    menu.aboutToShow.emit()
    assert actions["layers"].isEnabled()
    seen = []

    def inspect(view):
        view.show()
        app.processEvents()
        seen.append(len(view.pages))
        assert not view.previous.isEnabled() and view.next.isEnabled()
        view.next.click()
        assert view.number.value() == 2 and not view.next.isEnabled()
        assert view.print_button.isEnabled() and view.scene.items()
        scale = view.view.transform().m11()
        view.plus.click()
        assert view.view.transform().m11() > scale
        view.fit()
        assert view.level == 0
        view.print_button.click()
        view.previous.click()
        assert view.number.value() == 1
        view.close()

    monkeypatch.setattr(Preview, "exec", inspect)
    monkeypatch.setattr(QPrintDialog, "exec", lambda dialog: seen.append(dialog.maxPage()) or 0)
    monkeypatch.setattr("gui.preview.print_pages", lambda *args: pytest.fail("Печать отменена"))
    monkeypatch.setattr("gui.preview.QMessageBox.warning", lambda *args: pytest.fail(str(args)))
    actions["layers"].trigger()
    assert seen == [2, 2]
    assert window.pallet_page.viewport.layer_selector.value() == 2
    window.close()


def test_print_range_and_numbering(app, tmp_path, monkeypatch):
    path = tmp_path / "Выбор.pdf"
    printer = virtual_printer(path)
    doc = Document("Заказ", "Кузов", [("Позиция", 1)], [(1,)], paper="A3", orientation="landscape")
    printer.setPageLayout(doc.page_layout())
    pages = page_list([doc]*5)
    assert selected_numbers(printer, 5, 3) == [1, 2, 3, 4, 5]
    printer.setPrintRange(QPrinter.CurrentPage)
    assert selected_numbers(printer, 5, 3) == [3]
    printer.setPrintRange(QPrinter.PageRange)
    printer.setFromTo(2, 4)
    printer.setPageOrder(QPrinter.LastPageFirst)
    assert selected_numbers(printer, 5, 1) == [4, 3, 2]
    printer.setPageOrder(QPrinter.FirstPageFirst)
    seen = []
    original = doc.paint

    def capture(painter, index, rect, *, numbering):
        if painter.device() is printer:
            seen.append(numbering)
        original(painter, index, rect, numbering=numbering)

    monkeypatch.setattr(doc, "paint", capture)
    assert print_pages(printer, pages, 1) == 3
    assert seen == [(2, 5), (3, 5), (4, 5)]
    pdf = QPdfDocument()
    assert pdf.load(str(path)) == QPdfDocument.Error.None_
    assert pdf.pageCount() == 3
    for i in range(3):
        size = pdf.pagePointSize(i)
        assert (size.width(), size.height()) == pytest.approx((1191, 842), abs=1)
        assert not pdf.render(i, size.toSize()).isNull()
    pdf.close()


def test_preflight_before_printing(app, tmp_path):
    def fail(*args):
        raise ValueError("Ошибка разметки")

    path = tmp_path / "Листы.pdf"
    printer = virtual_printer(path)
    good = Document("Карта", "Заказ", [("Тип", 1)], [(1,)])
    bad = Document("Шаг", "Заказ", [("Тип", 1)], [(1,)], figure=fail)
    pages = page_list([good, bad])
    with pytest.raises(ValueError, match="Ошибка разметки"):
        print_pages(printer, pages, 1)
    assert not path.exists()
    view = Preview(None, "Заказ", pages)
    view.next.click()
    assert not view.print_button.isEnabled() and not view.scene.items()
    assert "Ошибка разметки" in view.status.text()
    view.previous.click()
    assert view.print_button.isEnabled()
    view.close()
