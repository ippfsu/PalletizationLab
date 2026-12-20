import pytest
from PySide6.QtGui import QImage, QPainter
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QFileDialog

from gui.pdf_export import documents
from main import MainWindow
from reports.layout import Document, Sheet
from reports.pdf import save_pdf
from tests.test_defaults_export import app
from tests.test_manual_workspace import wait_for_calculation


@pytest.fixture
def check_numbering(monkeypatch):
    # Some Qt backends outline glyphs. Check the actual strings sent to the
    # PDF painter independently of whether a PDF reader can extract text.
    drawn = []
    original = QPainter.drawText

    def capture(self, *args):
        if isinstance(args[-1], str) and args[-1].startswith("Лист "):
            drawn.append(args[-1])
        return original(self, *args)

    monkeypatch.setattr(QPainter, "drawText", capture)
    return drawn


def verify_pdf(path, sizes, drawn):
    assert drawn == [f"Лист {i+1} из {len(sizes)}" for i in range(len(sizes))]
    drawn.clear()
    pdf = QPdfDocument()
    assert pdf.load(str(path)) == QPdfDocument.Error.None_
    assert pdf.pageCount() == len(sizes)
    for i, size in enumerate(sizes):
        points = pdf.pagePointSize(i)
        assert (points.width(), points.height()) == pytest.approx(size, abs=1)
        image = pdf.render(i, points.toSize())
        assert not image.isNull()
        # The rightmost 30 mm of the footer contain only the page number.
        # Exclude the horizontal rule by checking the dark ink, not teal.
        assert any(image.pixelColor(x, y).green() < 90
                   for y in range(image.height()-85, image.height()-32)
                   for x in range(image.width()-116, image.width()-32))
        text = "".join(pdf.getAllText(i).text().split())
        if text:
            assert f"Лист{i+1}из{len(sizes)}" in text
    pdf.close()


def test_pdf_page_changes_and_continuations(app, tmp_path, check_numbering):
    a = Document("Листы", "Заказ", [("Позиция", 1)], [(i,) for i in range(60)])
    b = Document("Кузов", "Проект", [("Паллета", 1)], [(1,)], paper="A3", orientation="landscape")
    path = tmp_path / "Листы.pdf"
    assert len(a.pages) > 1 and save_pdf(path, [a, b])
    verify_pdf(path, [(595, 842)]*len(a.pages) + [(1191, 842)], check_numbering)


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


def test_pdf_menu_and_selection(app, tmp_path, monkeypatch, check_numbering):
    window = MainWindow()
    menu = window.pdf_menu
    menu.aboutToShow.emit()
    actions = {a.data(): a for a in menu.actions() if not a.isSeparator()}
    assert len(actions) == 8 and not any(a.isEnabled() for a in actions.values())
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
    verify_pdf(path, [(1191, 842)]*3, check_numbering)
    assert page.viewport.layer_selector.value() == 2
    assert len(list(documents(window, "layers"))) == 2
    assert len(list(documents(window, "single"))) == 1
    window.truck_page.calculate.click()
    wait_for_calculation(window)
    menu.aboutToShow.emit()
    assert actions["truck"].isEnabled()
    assert save_pdf(path, documents(window, "truck"))
    verify_pdf(path, [(1191, 842)], check_numbering)
    from unittest.mock import MagicMock
    monkeypatch.setattr("pyvista.Plotter", MagicMock())
    monkeypatch.setattr("gui.truck_export.render_pallet", lambda *_: image)
    assert actions["truck_overview"].isEnabled()
    actions["truck_overview"].trigger()
    verify_pdf(path, [(1191, 842)], check_numbering)
    window.truck_page.gap.setValue(20)
    menu.aboutToShow.emit()
    assert not actions["truck"].isEnabled() and not actions["truck_overview"].isEnabled()
    window.close()


def test_mixed_pdf_set(app, tmp_path, monkeypatch, check_numbering):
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
    verify_pdf(path, [(595, 842)]*5, check_numbering)
    assert len(list(documents(window, "steps"))) == 4
    assert len(list(documents(window, "mixed"))) == 1
    assert page.view.layer_selector.value() == 2
    window.close()


def test_packaged_production_documents(app):
    from visualization.render_check import check_production_documents

    check_production_documents()


def test_overview_repeats_header_and_keeps_card_rows(app, tmp_path, check_numbering):
    from PySide6.QtCore import Qt
    from reports.truck_overview import TruckOverview

    image = QImage(2100, 2240, QImage.Format_RGB32)
    image.fill(Qt.white)
    painter = QPainter(image)
    painter.fillRect(0, 0, 2100, 700, Qt.yellow)
    colors = [Qt.red, Qt.green, Qt.blue]
    for i, color in enumerate(colors):
        painter.fillRect(0, 700+i*500, 2100, 500, color)
    painter.end()
    doc = TruckOverview(image, Sheet(), 700, 3, 500)
    assert len(doc.pages) == 3
    for i, color in enumerate(colors):
        page = doc.image(i, dpi=72)
        assert page.pixelColor(300, 100) == Qt.yellow
        assert page.pixelColor(300, 400) == color
    check_numbering.clear()
    path = tmp_path / "Обзор.pdf"
    assert save_pdf(path, [doc])
    verify_pdf(path, [(842, 595)]*3, check_numbering)
    portrait = TruckOverview(image, Sheet("A4", "portrait"), 700, 3, 500)
    assert len(portrait.pages) == 1
