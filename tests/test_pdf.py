import pytest
from PySide6.QtGui import QImage
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QFileDialog

from gui.pdf_export import documents
from main import MainWindow
from reports.layout import Document, Sheet
from reports.pdf import save_pdf
from tests.test_defaults_export import app
from tests.test_manual_workspace import wait_for_calculation


def verify_pdf(path, sizes):
    pdf = QPdfDocument()
    assert pdf.load(str(path)) == QPdfDocument.Error.None_
    assert pdf.pageCount() == len(sizes)
    for i, size in enumerate(sizes):
        points = pdf.pagePointSize(i)
        assert (points.width(), points.height()) == pytest.approx(size, abs=1)
        assert not pdf.render(i, points.toSize()).isNull()
        text = "".join(pdf.getAllText(i).text().split())
        assert f"Лист{i+1}из{len(sizes)}" in text
    pdf.close()


def test_pdf_page_changes_and_continuations(app, tmp_path):
    a = Document("Листы", "Заказ", [("Позиция", 1)], [(i,) for i in range(60)])
    b = Document("Кузов", "Проект", [("Паллета", 1)], [(1,)], paper="A3", orientation="landscape")
    path = tmp_path / "Листы.pdf"
    assert len(a.pages) > 1 and save_pdf(path, [a, b])
    verify_pdf(path, [(595, 842)]*len(a.pages) + [(1191, 842)])


def test_pdf_no_partial_output(app, tmp_path):
    def fail(*args):
        raise ValueError("Ошибка схемы")

    path = tmp_path / "Карта.pdf"
    path.write_bytes(b"previous")
    doc = Document("Карта", "Заказ", [("Тип", 1)], [(1,)])
    assert not save_pdf(path, [doc, doc], lambda done, total: done < 1)
    assert path.read_bytes() == b"previous"
    broken = Document("Шаг", "Заказ", [("Тип", 1)], [(1,)], figure=fail)
    with pytest.raises(ValueError, match="Ошибка схемы"):
        save_pdf(path, [doc, broken])
    assert path.read_bytes() == b"previous"
    with pytest.raises(OSError):
        save_pdf(tmp_path / "missing" / "test.pdf", [doc])
    assert list(tmp_path.iterdir()) == [path]


def test_pdf_menu_and_selection(app, tmp_path, monkeypatch):
    window = MainWindow()
    menu = window.pdf_menu
    menu.aboutToShow.emit()
    actions = {a.data(): a for a in menu.actions() if not a.isSeparator()}
    assert len(actions) == 7 and not any(a.isEnabled() for a in actions.values())
    page = window.pallet_page
    page.box_quantity.setValue(2753)
    window.calculate_pallet()
    wait_for_calculation(window)
    page.order_selector.setCurrentIndex(1)
    page.viewport.layer_selector.setValue(2)
    window.sheet = Sheet("A3", "landscape")
    menu.aboutToShow.emit()
    assert {k for k, a in actions.items() if a.isEnabled()} == {"single", "layers", "single_set"}
    path = tmp_path / "Комплект.pdf"
    monkeypatch.setattr(QFileDialog, "exec", lambda self: True)
    monkeypatch.setattr(QFileDialog, "selectedFiles", lambda self: [str(path)])
    monkeypatch.setattr("gui.pdf_export.QMessageBox.warning", lambda *args: pytest.fail(str(args)))
    image = QImage(100, 80, QImage.Format_RGB32)
    image.fill(0xff99ddff)
    monkeypatch.setattr("gui.pallet_export._picture", lambda _: image)
    actions["single_set"].trigger()
    verify_pdf(path, [(1191, 842)]*3)
    assert page.viewport.layer_selector.value() == 2
    assert len(list(documents(window, "layers"))) == 2
    assert len(list(documents(window, "single"))) == 1
    window.truck_page.calculate.click()
    wait_for_calculation(window)
    menu.aboutToShow.emit()
    assert actions["truck"].isEnabled()
    assert save_pdf(path, documents(window, "truck"))
    verify_pdf(path, [(1191, 842)])
    window.truck_page.gap.setValue(20)
    menu.aboutToShow.emit()
    assert not actions["truck"].isEnabled()
    window.close()


def test_mixed_pdf_set(app, tmp_path, monkeypatch):
    from models.project import BundleSettings, OrderItem

    window = MainWindow()
    window.project.order = [OrderItem("Короб", 3, BundleSettings("rectangular", 600, 400, 10, 40)),
                            OrderItem("Вставка", 10, BundleSettings("rectangular", 600, 400, 10, 20))]
    window.project.order[1].set_boxes(193)
    window.pallet_page.max_height.setValue(944)
    page = window.mixed_page
    page.load()
    page.calculate()
    wait_for_calculation(window)
    page.view.layer_selector.setValue(2)
    image = QImage(100, 80, QImage.Format_RGB32)
    image.fill(0xff99ddff)
    monkeypatch.setattr("gui.pallet_export._picture", lambda _: image)
    path = tmp_path / "Сборная.pdf"
    assert save_pdf(path, documents(window, "mixed_set"))
    verify_pdf(path, [(595, 842)]*5)
    assert len(list(documents(window, "steps"))) == 4
    assert len(list(documents(window, "mixed"))) == 1
    assert page.view.layer_selector.value() == 2
    window.close()
