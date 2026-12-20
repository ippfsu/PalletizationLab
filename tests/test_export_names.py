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


def test_suggested_truck_names(app, monkeypatch):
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
    window.close()
