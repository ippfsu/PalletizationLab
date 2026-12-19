"""Per-user startup values, separate from saved project data."""
import json
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)

from geometry.dxf_importer import import_dxf
from gui.dxf_preview_dialog import DxfPreviewDialog
from gui.workspace import ALTERNATE_TIP, LOSS_TIP, BoxQuantity, layer_modes, NoWheelComboBox, NoWheelSpinBox, number, truck_gap
from models.project import Project


def factory():
    data = Project().to_dict()
    return {key: data[key] for key in ("name", "pallet", "bundle", "optimization", "truck",
                                       "auto_quantity", "box_quantity")} | {
        "show_strap": True,
        "mixed": {"quantity": 1, "kit": 0, "per_kit": 0, "repeat": True, "repeat_current": True}}


def settings():
    return QSettings("PalletizationLab", "PalletizationLab")


def read_defaults():
    data = factory()
    try:
        saved = json.loads(settings().value("defaults/v1", "{}"))
        mixed = saved.get("mixed", {})
        if isinstance(mixed, dict) and "repeat_current" not in mixed and mixed.get("repeat") is False:
            data["mixed"]["repeat_current"] = False
        for key, value in data.items():
            if isinstance(value, dict):
                for field, initial in value.items():
                    candidate = saved.get(key, {}).get(field, initial)
                    if field == "width_overhang_mm" and type(candidate) in (float, int):
                        value[field] = candidate
                    elif type(candidate) is type(initial) or (initial is None and isinstance(candidate, str)
                                                              and field == "dxf_source"):
                        value[field] = candidate
            elif type(saved.get(key)) is type(value):
                data[key] = saved[key]
    except (TypeError, ValueError, AttributeError):
        return factory()
    return data


class DefaultsDialog(QDialog):
    def __init__(self, data, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Редактировать умолчания")
        self.resize(665, 540)
        layout = QVBoxLayout(self)
        note = QLabel("Настройки применяются при запуске программы и создании новых проектов. "
                      "Видимость ленты обновляется сразу после сохранения.")
        note.setWordWrap(True)
        layout.addWidget(note)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        self.fields = {}

        def tab(title):
            widget = QWidget()
            tabs.addTab(widget, title)
            return QFormLayout(widget)

        def field(key, label, widget=None):
            if widget is None:
                widget = number(1)
            self.fields[key] = widget
            form.addRow(label, widget)
            return widget

        def integer(low, high):
            box = NoWheelSpinBox()
            box.setRange(low, high)
            return box

        form = tab("Проект и паллета")
        field("name", "Название проекта", QLineEdit())
        self.preset = NoWheelComboBox()
        self.preset.addItems(["1200 × 800 мм", "1200 × 1000 мм", "Нестандартный размер"])
        form.addRow("Типоразмер", self.preset)
        self.length = field("pallet.length_mm", "Длина")
        self.width = field("pallet.width_mm", "Ширина")
        self.preset.activated.connect(self.set_preset)
        self.length.valueChanged.connect(self.sync_preset)
        self.width.valueChanged.connect(self.sync_preset)
        field("pallet.base_height_mm", "Высота основания")
        field("pallet.max_total_height_mm", "Макс. общая высота")
        x = field("pallet.max_overhang_mm", "Свес по длине (+) или отступ (−)")
        x.setRange(-100000, 100000)
        y = field("pallet.width_overhang_mm", "Свес по ширине (+) или отступ (−)")
        y.setRange(-100000, 100000)
        self.separate = QCheckBox("Раздельно по длине и ширине")
        form.addRow(self.separate)

        def sync():
            y.setEnabled(self.separate.isChecked())
            if not self.separate.isChecked():
                y.setValue(x.value())

        self.separate.toggled.connect(sync)
        x.valueChanged.connect(sync)
        sync()

        form = tab("Пачка")
        mode = field("bundle.mode", "Геометрия", NoWheelComboBox())
        mode.addItem("Прямоугольная по размерам", "rectangular")
        mode.addItem("DXF по габаритам", "dxf_bounds")
        mode.addItem("DXF по контуру · один слой", "polygonal")
        mode.addItem("DXF по контуру · несколько слоёв", "polygonal_stack")
        field("bundle.box_length_mm", "Длина коробки")
        field("bundle.box_width_mm", "Ширина коробки")
        field("bundle.single_box_height_mm", "Высота одной коробки")
        field("bundle.boxes_per_bundle", "Коробок в пачке", integer(1, 100000))
        field("box_quantity", "Количество коробок", BoxQuantity())
        strap = field("show_strap", "Отображать ленту", QCheckBox())
        strap.setToolTip("Только для прямоугольных пачек в обоих режимах и при печати. На расчёт не влияет.")
        self.dxf_label = QLabel()
        self.dxf_label.setWordWrap(True)
        form.addRow("Исходный DXF", self.dxf_label)
        actions = QHBoxLayout()
        for title, slot in (("Выбрать контур…", self.choose_dxf), ("Очистить", self.clear_dxf)):
            button = QPushButton(title)
            button.clicked.connect(slot)
            actions.addWidget(button)
        form.addRow(actions)

        form = tab("Расчёт")
        modes = field("optimization.layer_mode", "Способ формирования слоёв", layer_modes())
        alternate = field("optimization.alternate_layers", "Чередовать слои", QCheckBox())
        loss = field("optimization.allow_capacity_loss", "Допускать снижение вместимости ради перевязки", QCheckBox())

        alternate.setToolTip(ALTERNATE_TIP)
        calculation_form = form
        loss.setToolTip(LOSS_TIP)

        def update_mode():
            mode = modes.currentData()
            calculation_form.setRowVisible(alternate, mode == "auto")
            alternate.setEnabled(mode == "auto")
            loss.setEnabled(mode == "bond" or (mode == "auto" and alternate.isChecked()))

        modes.currentIndexChanged.connect(update_mode)
        alternate.toggled.connect(update_mode)
        update_mode()
        support = field("optimization.minimum_support_percent", "Минимальная опора")
        support.setRange(0, 100)
        support.setSuffix(" %")
        objective = field("optimization.objective", "Цель", NoWheelComboBox())
        objective.addItem("Максимум коробок", "max_boxes")
        objective.addItem("Максимальная плотность", "max_density")
        field("optimization.time_limit_seconds", "Лимит времени", integer(1, 3600)).setSuffix(" с")

        form = tab("Сборный груз")
        field("auto_quantity", "Автоподбор по паллете на группу", QCheckBox())
        field("mixed.quantity", "Пачек в новой позиции", integer(1, 1000000))
        field("mixed.kit", "Комплект №", integer(0, 1000000)).setSpecialValueText("Нет")
        field("mixed.per_kit", "Пачек в комплекте", integer(0, 1000000)).setSpecialValueText("Макс")
        current = field("mixed.repeat_current", "Повторять слой на всех уровнях текущей паллеты", QCheckBox())
        whole = field("mixed.repeat", "Повторять слой на всех уровнях и паллетах заказа", QCheckBox())
        current.toggled.connect(whole.setEnabled)
        whole.setEnabled(current.isChecked())

        form = tab("Кузов")
        field("truck.length_mm", "Длина")
        field("truck.width_mm", "Ширина")
        field("truck.height_mm", "Высота")
        field("truck.gap_mm", "Расстояние между паллетами", truck_gap())
        field("truck.pallet_count", "Паллет при автоподборе смешанного заказа", integer(1, 1000))
        buttons = QDialogButtonBox()
        buttons.addButton("Заводские значения", QDialogButtonBox.ResetRole).clicked.connect(
            lambda: self.populate(factory()))
        buttons.addButton("Сохранить", QDialogButtonBox.AcceptRole)
        buttons.addButton("Отмена", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.populate(data)

    def sync_preset(self):
        pair = self.length.value(), self.width.value()
        self.preset.setCurrentIndex({(1200, 800): 0, (1200, 1000): 1}.get(pair, 2))

    def set_preset(self, index):
        if index < 2:
            self.length.setValue(1200)
            self.width.setValue((800, 1000)[index])

    def clear_dxf(self):
        self.set_dxf(None, 0)

    def set_dxf(self, path, index):
        self.path, self.index = path, index
        self.dxf_label.setText(f"{Path(path).name} · контур {index+1}" if path else "Не выбран")
        self.dxf_label.setToolTip(path or "")

    def choose_dxf(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите DXF", "", "DXF (*.dxf)")
        if path:
            try:
                dialog = DxfPreviewDialog(import_dxf(path), parent=self)
                if dialog.exec():
                    self.set_dxf(path, dialog.selected_index)
                    if self.fields["bundle.mode"].currentIndex() == 0:
                        self.fields["bundle.mode"].setCurrentIndex(1)
            except Exception as exc:
                QMessageBox.warning(self, "Ошибка DXF", str(exc))

    def populate(self, data):
        self.separate.setChecked(data["pallet"].get("width_overhang_mm") is not None)
        self.set_dxf(data["bundle"]["dxf_source"], data["bundle"]["dxf_candidate_index"])
        for key, widget in self.fields.items():
            section, _, name = key.partition(".")
            value = data[section][name] if name else data[section]
            if key == "pallet.width_overhang_mm" and value is None:
                value = data["pallet"]["max_overhang_mm"]
            if isinstance(widget, QLineEdit):
                widget.setText(value)
            elif isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, NoWheelComboBox):
                widget.setCurrentIndex(max(0, widget.findData(value)))
            else:
                widget.setValue(value)

    def accept(self):
        data = factory()
        for key, widget in self.fields.items():
            section, _, name = key.partition(".")
            if isinstance(widget, QLineEdit):
                value = widget.text().strip() or "Новый проект"
            elif isinstance(widget, QCheckBox):
                value = widget.isChecked()
            elif isinstance(widget, NoWheelComboBox):
                value = widget.currentData()
            else:
                value = widget.value()
            if name:
                data[section][name] = value
            else:
                data[section] = value
        if not self.separate.isChecked():
            data["pallet"]["width_overhang_mm"] = None
        if data["pallet"]["max_total_height_mm"] <= data["pallet"]["base_height_mm"]:
            QMessageBox.warning(self, "Высота", "Общая высота должна превышать высоту основания.")
            return
        if self.path and not Path(self.path).is_file():
            QMessageBox.warning(self, "Исходный DXF", "Файл не найден. Выберите другой DXF или очистите поле.")
            return
        data["bundle"].update(dxf_source=self.path, dxf_candidate_index=self.index)
        store = settings()
        store.setValue("defaults/v1", json.dumps(data, ensure_ascii=False))
        store.sync()
        if store.status() != QSettings.NoError:
            QMessageBox.warning(self, "Настройки", "Не удалось записать умолчания.")
            return
        self.data = data
        super().accept()
