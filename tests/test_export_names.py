from PySide6.QtWidgets import QFileDialog

from gui import pdf_export, truck_export
from main import MainWindow
from reports.names import export_name, order_name
from tests.test_defaults_export import app
from tests.test_manual_workspace import wait_for_calculation


def test_portable_names():
    assert order_name("  Велес 400х300х200. ") == "Велес 400х300х200"
    assert order_name("Тест/А:Б*1") == "Тест_А_Б_1"
    assert order_name("..") == "Заказ"
    assert order_name("CON.txt") == "_CON.txt"
    name = export_name("Ю"*500, "Послойные схемы - паллета 4 - 0001 - Схема A")
    assert len((name+".png").encode()) <= 255 and name.endswith("0001 - Схема A")


def test_suggested_truck_names(app, monkeypatch, tmp_path):
    window = MainWindow()
    window.project.name = "Велес 400х300х200"
    window.calculate_pallet()
    wait_for_calculation(window)
    window.calculate_truck()
    wait_for_calculation(window)
    names = []
    monkeypatch.setattr(QFileDialog, "selectFile", lambda self, name: names.append(name))
    monkeypatch.setattr(QFileDialog, "exec", lambda self: 0)
    truck_export.export_dialog(window)
    pdf_export.export_dialog(window, "truck", "Карта загрузки автомобиля")
    assert names == ["Велес 400х300х200 - загрузка автомобиля.png",
                     "Велес 400х300х200 - загрузка автомобиля.pdf"]
    window.project_file = tmp_path / "Новая смена.json"
    truck_export.export_dialog(window)
    pdf_export.export_dialog(window, "truck", "Карта загрузки автомобиля")
    assert names[-2:] == ["Новая смена - загрузка автомобиля.png",
                          "Новая смена - загрузка автомобиля.pdf"]
    window.close()


def test_document_menus_and_png_sets(app, tmp_path, monkeypatch):
    from PySide6.QtGui import QImage
    from gui.pdf_export import documents

    window = MainWindow()
    window._save_to(tmp_path / "Смена 12.5.json")
    assert window.export_project_name == "Смена 12.5"
    image = QImage(80, 60, QImage.Format_RGB32)
    image.fill(0xff99ddff)
    monkeypatch.setattr("gui.pallet_export._picture", lambda _: image)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    warnings = []
    monkeypatch.setattr("gui.pallet_export.QMessageBox.warning", lambda *args: warnings.append(args[-1]))

    def menus():
        result = []
        for menu in (window.png_menu, window.pdf_menu, window.preview_menu):
            menu.aboutToShow.emit()
            actions = {a.data(): a for a in menu.actions() if not a.isSeparator()}
            result.append([(key, a.text(), a.isEnabled()) for key, a in actions.items()])
            assert all(a.isEnabled() or " — " in a.text() for a in actions.values())
        assert len(actions) == 8 and result[0] == result[1] == result[2]
        return {a.data(): a for a in window.png_menu.actions() if not a.isSeparator()}

    assert not any(a.isEnabled() for a in menus().values())
    window.pallet_page.box_quantity.setValue(2753)
    window.calculate_pallet()
    wait_for_calculation(window)
    for kind in ("single_set", "mixed_set"):
        if kind == "mixed_set":
            window.pallet_page.add_to_mixed.click()
            window.mixed_page.calculate()
            wait_for_calculation(window)
        actions = menus()
        assert actions[kind].isEnabled()
        count = sum(len(doc.pages) for doc in documents(window, kind))
        previous = set(tmp_path.iterdir())
        actions[kind].trigger()
        assert not warnings
        folder, = set(tmp_path.iterdir()) - previous
        assert folder.name.startswith("Смена 12.5 - ")
        images = list(folder.glob("Смена 12.5 - *.png"))
        assert len(images) == count >= 2
        assert all(not QImage(str(path)).isNull() for path in images)
    window.mixed_page.blocked = "Паллета № 1. Нет опоры."
    window.mixed_page.export_card.setEnabled(False)
    window.mixed_page.export_steps.setEnabled(False)
    assert menus()["mixed_set"].toolTip() == window.mixed_page.blocked
    window.close()


def test_saved_project_view_names(app, tmp_path, monkeypatch):
    window = MainWindow()
    window.project_file = tmp_path / "Новая смена.json"
    names = []
    monkeypatch.setattr(QFileDialog, "selectFile", lambda self, name: names.append(name))
    monkeypatch.setattr(QFileDialog, "exec", lambda self: 0)
    window.mixed_page.shown = 3
    for view in (window.pallet_page.viewport, window.mixed_page.view):
        monkeypatch.setattr(view, "drawn_pallet", object())
        view.save_png(False)
    assert names == ["Новая смена - 3D-вид паллеты.png", "Новая смена - 3D-вид сборной паллеты № 3.png"]
    window.close()


def test_report_name_after_order_edit_and_save_as(app, tmp_path, monkeypatch):
    from gui.batch import Options, groups
    from gui.pallet_export import selected_data, selected_mixed_data
    from gui.truck_export import selected_truck

    window = MainWindow()
    path = tmp_path / "Заказ 42.json"
    window._save_to(path)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(path), ""))
    window.open_project()
    wait_for_calculation(window)
    window.pallet_page.box_quantity.setValue(800)
    window.calculate_pallet()
    wait_for_calculation(window)
    window.pallet_page.add_to_mixed.click()
    page = window.mixed_page
    page.table.item(0, 0).setText("Упаковка")
    page.table.cellWidget(0, 3).setValue(12)
    page.calculate()
    wait_for_calculation(window)
    window.calculate_truck()
    wait_for_calculation(window)

    def check(name):
        assert window.windowTitle().startswith(name + " — ")
        assert window.export_project_name == name
        single, _ = selected_data(window)
        assert single.project == single.parts[0].name == name
        assert selected_mixed_data(page).project == name
        assert selected_truck(window).project == name
        for mixed in (False, True):
            data, _, _ = next(groups(window, Options(mixed)))
            assert data.project == name
        assert page.rows[0].name == "Упаковка"

    check("Заказ 42")
    window._save_to(tmp_path / "Заказ 43.json")
    check("Заказ 43")
    # Open a renamed copy without editing or recalculating it.
    path = tmp_path / "Номер 44.json"
    path.write_bytes((tmp_path / "Заказ 43.json").read_bytes())
    window.close()
    window = MainWindow()
    window.open_project()
    wait_for_calculation(window)
    page = window.mixed_page
    check("Номер 44")
    window.project.name = "Смена Б"
    window._save_to(tmp_path / "Копия.json")
    assert selected_mixed_data(page).project == "Копия (Смена Б)"
    assert window.project.name == "Смена Б" and window.export_project_name == "Копия"
    window.close()
