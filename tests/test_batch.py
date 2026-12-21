from unittest.mock import MagicMock

import pytest
from PySide6.QtGui import QImage
from PySide6.QtPdf import QPdfDocument

from gui.batch import Options, groups, packet, save_batch, truck_available
from main import MainWindow
from optimization.search_control import SearchStopped
from tests.test_defaults_export import app
from tests.test_manual_workspace import wait_for_calculation


@pytest.fixture
def window(app, monkeypatch):
    monkeypatch.setattr("pyvista.Plotter", MagicMock())
    image = QImage(80, 60, QImage.Format_RGB32)
    image.fill(0xff99ddff)
    monkeypatch.setattr("gui.batch.render_pallet", lambda *_: image)
    monkeypatch.setattr("gui.truck_export.render_pallet", lambda *_: image)
    w = MainWindow()
    yield w
    w.close()


def test_order_batch(window, tmp_path):
    window.project.name = "Велес 400х300х200"
    page = window.pallet_page
    page.box_quantity.setValue(2753)
    window.calculate_pallet()
    wait_for_calculation(window)
    page.order_selector.setCurrentIndex(1)
    page.viewport.layer_selector.setValue(2)
    scene = page.viewport.full_scene
    window.calculate_truck()
    wait_for_calculation(window)
    assert truck_available(window, False) and not truck_available(window, True)
    options = Options(False, details=True, truck=True, order="123", note="Участок 2")
    items = list(groups(window, options))
    assert [(d.number, d.boxes, copies) for d, _, copies in items] == [(1, 1280, 2), (3, 193, 1)]
    folder = save_batch(window, tmp_path, options, lambda _: True)
    assert folder.name == "Велес 400х300х200"
    assert {p.stem for p in folder.iterdir()} == {
        "Велес 400х300х200 - карта и послойные схемы - Паллеты 0001–0002",
        "Велес 400х300х200 - карта и послойные схемы - Паллета 0003",
        "Велес 400х300х200 - загрузка автомобиля"}
    pdf = QPdfDocument()
    assert pdf.load(str(folder / "Велес 400х300х200 - карта и послойные схемы - Паллета 0003.pdf")) == QPdfDocument.Error.None_
    assert pdf.pageCount() == 3
    pdf.close()
    assert page.viewport.full_scene is scene and page.viewport.layer_selector.value() == 2
    previous = {p.name: p.read_bytes() for p in folder.iterdir()}
    with pytest.raises(SearchStopped):
        save_batch(window, tmp_path, options, lambda label: "0003" not in label)
    assert list(tmp_path.iterdir()) == [folder]
    assert previous == {p.name: p.read_bytes() for p in folder.iterdir()}
    other = save_batch(window, tmp_path, Options(False, png=True, overview=True), lambda _: True)
    assert QImage(str(next(other.glob("*3D*.png")))).width() == 2100
    assert next(other.glob("*3D*.pdf")).read_bytes().startswith(b"%PDF")
    assert other.name == "Велес 400х300х200 (2)"
    assert len(list(other.glob("Велес 400х300х200 - карта укладки - *.png"))) == 2


def test_mixed_ranges_and_short_bundle(window, tmp_path):
    page = window.mixed_page
    window.pallet_page.box_quantity.setValue(3833)
    window.pallet_page.add_to_mixed.click()
    page.calculate()
    wait_for_calculation(window)
    scene = page.view.full_scene
    options = Options(True, details=True, note="Цех", order="42")
    items = list(groups(window, options))
    assert [(d.number, d.boxes, copies) for d, _, copies in items] == [(1, 1280, 2), (3, 1273, 1)]
    data, _, copies = items[0]
    image = QImage(80, 60, QImage.Format_RGB32)
    docs = list(packet(window, options, data, image, copies))
    assert len(docs) == 2
    assert docs[1].title.startswith("Шаги 1–8 из 8")
    assert "Уложите 8 одинаковых слоёв" in docs[1].project
    assert docs[1].pages[-1].rows[-2].cells[-2:] == ("8", "160")
    assert docs[1].pages[-1].rows[-1].cells[-2:] == ("64", "1280")
    last, _, count = items[-1]
    short = list(packet(window, options, last, image, count))
    assert len(short) == 3
    assert short[1].title.startswith("Шаги 1–7 из 8")
    assert short[2].title.startswith("Шаг 8 из 8")
    assert "неполная" in short[2].pages[0].rows[0].cells[1]
    assert [doc.pages[-1].rows[-1].cells[-1] for doc in short[1:]] == ["1120", "153"]
    for doc in docs:
        assert "№ 1–2" in doc.title and "Цех" in doc.project and "Заказ № 42" in doc.project
    folder = save_batch(window, tmp_path, options, lambda _: True)
    assert len(list(folder.glob("*.pdf"))) == 2 and page.view.full_scene is scene
    page.input_key = None
    with pytest.raises(ValueError, match="Пересчитайте"):
        save_batch(window, tmp_path, options, lambda _: True)
    assert list(tmp_path.iterdir()) == [folder]


def test_batch_menu_defaults(window, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QFileDialog

    window._save_to(tmp_path / "Заказ 123.json")
    window.calculate_pallet()
    wait_for_calculation(window)

    def accept(dialog):
        source, formats = dialog.findChildren(QComboBox)
        assert source.currentData() is False and formats.currentText() == "PDF"
        details, truck, overview = dialog.findChildren(QCheckBox)
        assert not overview.isEnabled()
        assert not details.isChecked() and not truck.isEnabled()
        formats.setCurrentIndex(2)
        return QDialog.Accepted

    monkeypatch.setattr(QDialog, "exec", accept)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    monkeypatch.setattr("gui.batch.QMessageBox.warning", lambda *args: pytest.fail(str(args)))
    window.batch_action.trigger()
    assert len(list(tmp_path.glob("*/*.pdf"))) == len(list(tmp_path.glob("*/*.png"))) == 1
    folder = tmp_path / "Заказ 123"
    assert folder.is_dir() and all(p.name.startswith("Заказ 123 - ") for p in folder.iterdir())


def test_reopen_compacted_order_and_export(window, tmp_path, monkeypatch):
    from models.project import BundleSettings, OrderItem

    for i, (x, y) in enumerate([(381, 300), (381, 300), (160, 200)]):
        row = OrderItem(f"Пачка {i+1}", 1, BundleSettings("rectangular", x, y, 10, 20))
        row.set_boxes(971)
        window.project.order.append(row)
    window.project.optimization.alternate_layers = True
    page = window.mixed_page
    page.load()
    page.calculate()
    wait_for_calculation(window, timeout=20)
    page.ranges.setCurrentIndex(1)
    wait_for_calculation(window)
    page.view.layer_selector.setValue(6)
    window.calculate_truck()
    wait_for_calculation(window)
    expected = window.truck_page.result
    assert expected.boxes == 2913
    path = tmp_path / "2913.json"
    window._save_to(path)
    monkeypatch.setattr("main.QFileDialog.getOpenFileName", lambda *args: (str(path), ""))
    other = MainWindow()
    try:
        other.open_project()
        wait_for_calculation(other)
        restored = other.mixed_page
        assert restored.pallets == page.pallets
        assert restored.shown == 2 and restored.view.layer_selector.value() == 6
        assert other.truck_page.result == expected and truck_available(other, True)
        options = Options(True, details=True, truck=True, png=True)
        assert [(d.boxes, d.height_mm, scene.bundle_count, copies)
                for d, scene, copies in groups(other, options)] == [
                    (1271, 1744, 64, 1), (1642, 1544, 83, 1)]
        from reports.pdf import save_pdf
        totals = []

        def capture_totals(target, documents, progress):
            assert all(doc.project.startswith("2913") for doc in documents)
            # Check the printed total independently of platform PDF text extraction.
            totals.append(int(documents[0].pages[-1].rows[-1].cells[-1]))
            return save_pdf(target, documents, progress)

        monkeypatch.setattr("gui.batch.save_pdf", capture_totals)
        folder = save_batch(other, tmp_path, options, lambda _: True)
        assert folder.name == "2913"
        assert all(p.name.startswith("2913 - ") for p in folder.iterdir())
        assert totals == [1271, 1642, 2913]
        files = list(folder.glob("*.pdf"))
        assert len(files) == 3
        pages = 0
        for path in files:
            pdf = QPdfDocument()
            assert pdf.load(str(path)) == QPdfDocument.Error.None_
            pages += pdf.pageCount()
            assert not pdf.render(0, pdf.pagePointSize(0).toSize()).isNull()
            pdf.close()
        images = list(folder.glob("*.png"))
        assert len(images) == pages
        assert all(not QImage(str(path)).isNull() for path in images)
        assert restored.shown == 2 and restored.view.layer_selector.value() == 6
    finally:
        other.close()
