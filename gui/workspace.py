from __future__ import annotations

from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QFormLayout, QGroupBox, QLabel,
    QDoubleSpinBox, QSpinBox, QComboBox, QCheckBox, QPushButton,
    QSplitter, QTableWidget, QTableWidgetItem, QHeaderView, QScrollArea
)
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction
from visualization.viewport import Viewport
from gui.truck_plan import TruckPlan


class NoWheelDoubleSpinBox(QDoubleSpinBox):
    """Let the parent scroll area handle the wheel instead of changing values."""
    def wheelEvent(self, event):
        event.ignore()


class NoWheelSpinBox(QSpinBox):
    def wheelEvent(self, event):
        event.ignore()


class BoxQuantity(NoWheelSpinBox):
    def __init__(self):
        super().__init__()
        self.setRange(0, 2147483647)
        self.setSpecialValueText("Максимум в машину")
        self.setToolTip("Общий заказ в коробках. Очистите поле или введите 0 для заполнения машины.")
        self.setKeyboardTracking(False)

    def fixup(self, text):
        return "0" if not text.strip() else super().fixup(text)


class NoWheelComboBox(QComboBox):
    def wheelEvent(self, event):
        event.ignore()


def number(value: float, maximum: float = 100000.0) -> QDoubleSpinBox:
    widget = NoWheelDoubleSpinBox()
    widget.setRange(0.01, maximum)
    widget.setDecimals(2)
    widget.setValue(value)
    widget.setSuffix(" мм")
    return widget


def truck_gap():
    widget = number(1)
    widget.setMinimum(0)
    widget.setValue(0)
    widget.setToolTip("Минимальный зазор между габаритами загруженных паллет. У стенок зазор не добавляется.")
    return widget


LOSS_TIP = ("Если включено, программа может выбрать меньше пачек на паллете ради лучшей "
            "перевязки. Для полного заказа может потребоваться больше паллет. "
            "В режиме вертикальных стопок опция не применяется.")


ALTERNATE_TIP = ("В автоматическом режиме разрешает чередование слоёв для перевязки. "
                 "Если выключено, для одного изделия повторяется исходный слой. "
                 "В сборном грузе отключается дополнительный поворот уровней, "
                 "но разные позиции могут стоять друг над другом.")


def layer_modes():
    combo = NoWheelComboBox()
    modes = [
        ("Автоматический", "auto",
         "Программа выбирает схему с учётом вместимости и опоры. "
         "Для чередования включите «Чередовать слои» на вкладке «Паллетизация»."),
        ("С перевязкой", "bond",
         "Предпочтение получают схемы, где верхняя пачка опирается на несколько нижних. "
         "Если допустимой перевязки нет, сохраняется обычная укладка. "
         "Снижение вместимости разрешается отдельно."),
        ("Вертикальные стопки", "vertical",
         "Каждая пачка стоит точно над пачкой той же позиции заказа с тем же поворотом "
         "и переворотом. Рядом могут быть стопки разных изделий и разной высоты. "
         "Число уровней ограничено доступной высотой и заказом."),
    ]
    for title, key, tip in modes:
        combo.addItem(title, key)
        combo.setItemData(combo.count()-1, tip, Qt.ItemDataRole.ToolTipRole)

    def update_tip(index):
        combo.setToolTip(combo.itemData(index, Qt.ItemDataRole.ToolTipRole) or "")

    combo.currentIndexChanged.connect(update_tip)
    update_tip(combo.currentIndex())
    return combo


class PalletWorkspace(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        root = QHBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter)

        left_content = QWidget()
        left_layout = QVBoxLayout(left_content)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(9)
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QScrollArea.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_scroll.setWidget(left_content)

        pallet_box = QGroupBox("Параметры паллеты")
        form = QFormLayout(pallet_box)
        self.pallet_preset = NoWheelComboBox()
        self.pallet_preset.addItems(["1200 × 800 мм", "1200 × 1000 мм", "Нестандартный размер"])
        self.pallet_length = number(1200)
        self.pallet_width = number(800)
        self.base_height = number(144)
        self.max_height = number(1800)
        self.max_overhang = NoWheelDoubleSpinBox()
        self.max_overhang.setRange(-100000, 100000)
        self.max_overhang.setToolTip("Отрицательное значение задаёт обязательный отступ от края.")
        self.max_overhang.setDecimals(2)
        self.max_overhang.setValue(0)
        self.max_overhang.setSuffix(" мм")
        form.addRow("Типоразмер", self.pallet_preset)
        form.addRow("Длина", self.pallet_length)
        form.addRow("Ширина", self.pallet_width)
        form.addRow("Высота основания", self.base_height)
        form.addRow("Макс. общая высота", self.max_height)
        self.split_overhang = QCheckBox("Раздельно по длине и ширине")
        self.width_overhang = number(1)
        self.width_overhang.setRange(-100000, 100000)
        self.width_overhang.setToolTip("Минус задаёт обязательный отступ спереди и сзади.")
        form.addRow("Свес", self.max_overhang)
        form.addRow("Свес по ширине", self.width_overhang)
        form.addRow(self.split_overhang)

        def sync_overhang():
            separate = self.split_overhang.isChecked()
            form_pallet.labelForField(self.max_overhang).setText("Свес по длине" if separate else "Свес")
            form_pallet.setRowVisible(self.width_overhang, separate)
            if not separate:
                self.width_overhang.setValue(self.max_overhang.value())

        form_pallet = form
        self.max_overhang.valueChanged.connect(sync_overhang)
        self.split_overhang.toggled.connect(sync_overhang)
        sync_overhang()
        left_layout.addWidget(pallet_box)

        bundle_box = QGroupBox("Параметры пачки")
        bundle_form = QFormLayout(bundle_box)
        self.bundle_mode = NoWheelComboBox()
        self.bundle_mode.addItem("Прямоугольная по размерам", "rectangular")
        self.bundle_mode.addItem("DXF-контур, расчёт по габаритам", "dxf_bounds")
        self.bundle_mode.addItem("DXF по контуру · один слой", "polygonal")
        self.bundle_mode.addItem("DXF по контуру · несколько слоёв", "polygonal_stack")
        self.box_length = number(400)
        self.box_width = number(300)
        self.single_height = number(10)
        self.boxes_count = NoWheelSpinBox()
        self.boxes_count.setRange(1, 100000)
        self.boxes_count.setValue(20)
        self.mirror_enabled = QCheckBox("Разрешить переворот DXF")
        self.mirror_enabled.setChecked(True)
        self.mirror_enabled.setToolTip("Физический переворот пачки. Настройка передаётся при добавлении и замене позиции.")
        self.dxf_label = QLabel("Файл DXF не выбран")
        self.dxf_label.setWordWrap(True)
        self.import_dxf_button = QPushButton("Импортировать DXF…")
        self.preview_dxf_button = QPushButton("Проверить геометрию…")
        self.preview_dxf_button.setEnabled(True)
        self.box_quantity = BoxQuantity()
        bundle_form.addRow("Геометрия", self.bundle_mode)
        bundle_form.addRow("Длина коробки", self.box_length)
        bundle_form.addRow("Ширина коробки", self.box_width)
        bundle_form.addRow("Высота одной коробки", self.single_height)
        bundle_form.addRow("Коробок в пачке", self.boxes_count)
        bundle_form.addRow("Количество коробок", self.box_quantity)
        bundle_form.addRow("", self.mirror_enabled)
        bundle_form.addRow("DXF", self.dxf_label)
        bundle_form.addRow("", self.import_dxf_button)
        bundle_form.addRow("", self.preview_dxf_button)
        left_layout.addWidget(bundle_box)

        opt_box = QGroupBox("Настройки оптимизации")
        opt_form = QFormLayout(opt_box)
        self.alternate = QCheckBox("Чередовать слои")
        self.alternate.setToolTip(ALTERNATE_TIP)
        self.alternate.setChecked(True)
        self.support = NoWheelDoubleSpinBox()
        self.support.setRange(0, 100)
        self.support.setSuffix(" %")
        self.support.setValue(95)
        self.time_limit = NoWheelSpinBox()
        self.time_limit.setRange(1, 3600)
        self.time_limit.setValue(60)
        self.objective = NoWheelComboBox()
        self.objective.addItem("Максимум коробок", "max_boxes")
        self.objective.addItem("Максимальная плотность", "max_density")
        self.layer_mode = layer_modes()
        self.allow_loss = QCheckBox("Допускать снижение вместимости ради перевязки")
        self.allow_loss.setToolTip(LOSS_TIP)
        opt_form.addRow("Способ формирования слоёв", self.layer_mode)
        opt_form.addRow(self.alternate)
        opt_form.addRow(self.allow_loss)
        self.layer_mode.currentIndexChanged.connect(self._update_mode)
        self.alternate.toggled.connect(self._update_mode)
        opt_form.addRow("Минимальная опора", self.support)
        opt_form.addRow("Цель оптимизации", self.objective)
        opt_form.addRow("Лимит времени", self.time_limit)
        left_layout.addWidget(opt_box)
        self.calculate_button = QPushButton("Рассчитать укладку")
        self.calculate_button.setObjectName("primaryButton")
        self.calculate_button.setEnabled(True)
        self.calculate_button.setToolTip("Запустить прямоугольный оптимизатор")
        left_layout.addWidget(self.calculate_button)
        self.add_to_mixed = QPushButton("Добавить в сборный груз")
        self.add_to_mixed.setToolTip("Без количества коробок добавляется одна пачка.")
        left_layout.addWidget(self.add_to_mixed)
        self.manual_button = QPushButton("Ручная укладка…")
        left_layout.addWidget(self.manual_button)
        self.variant_selector = NoWheelComboBox()
        self.variant_selector.setEnabled(False)
        self.variant_selector.addItem("Варианты укладки появятся после расчёта")
        left_layout.addWidget(self.variant_selector)
        self.edit_variant = QPushButton("Редактировать выбранный вариант…")
        self.edit_variant.setEnabled(False)
        left_layout.addWidget(self.edit_variant)
        self.order_summary = QLabel()
        self.order_summary.setWordWrap(True)
        self.order_selector = NoWheelComboBox()
        self.order_selector.hide()
        left_layout.addWidget(self.order_summary)
        left_layout.addWidget(self.order_selector)
        self.export_card = QPushButton("Карта укладки (PNG)…")
        self.export_card.setEnabled(False)
        self.export_card.setToolTip("Карта для выбранной паллеты. При показе всех слоёв на схеме будет первый.")
        left_layout.addWidget(self.export_card)
        self.export_layers = QPushButton("Послойные схемы (PNG)…")
        self.export_layers.setToolTip("Сохранить все отличающиеся схемы выбранной паллеты в новую папку.")
        self.export_layers.setEnabled(False)
        left_layout.addWidget(self.export_layers)
        left_layout.addStretch(1)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        vertical_splitter = QSplitter(Qt.Orientation.Vertical)
        vertical_splitter.setChildrenCollapsible(False)
        right_layout.addWidget(vertical_splitter)
        self.viewport = Viewport()
        vertical_splitter.addWidget(self.viewport)
        results = QGroupBox("Результаты расчёта")
        results_layout = QVBoxLayout(results)
        self.results_table = QTableWidget(11, 2)
        self.results_table.setHorizontalHeaderLabels(["Показатель", "Значение"])
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.results_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for row, label in enumerate(["Пачек на слое", "Количество слоёв", "Всего пачек", "Всего коробок", "Общая высота", "Заполнение площади", "Максимальный свес", "Площадь свеса", "Минимальная опора слоя", "Опора на паллете", "Схема слоёв"]):
            self.results_table.setItem(row, 0, QTableWidgetItem(label))
            self.results_table.setItem(row, 1, QTableWidgetItem("—"))
        self.results_table.hideRow(9)
        self.results_table.hideRow(10)
        results_layout.addWidget(self.results_table)
        vertical_splitter.addWidget(results)
        vertical_splitter.setSizes([650, 200])
        vertical_splitter.setStretchFactor(0, 4)
        vertical_splitter.setStretchFactor(1, 1)

        splitter.addWidget(left_scroll)
        splitter.addWidget(right)
        splitter.setSizes([360, 900])

        self.dxf_geometry = None
        self.dxf_source_path = None
        self.dxf_candidate_index = 0
        self.pallet_preset.currentIndexChanged.connect(self._apply_preset)
        self.bundle_mode.currentIndexChanged.connect(self._update_mode)
        self._update_mode()

    def set_dxf_geometry(self, source_path, candidate, candidate_index=0):
        self.dxf_source_path = str(source_path)
        self.dxf_geometry = candidate.geometry
        self.dxf_candidate_index = int(candidate_index)
        self.dxf_label.setText(f"{candidate.length_mm:.1f} × {candidate.width_mm:.1f} мм; отверстий: {candidate.holes_count}\n{source_path}")
        self.preview_dxf_button.setEnabled(True)

    def clear_dxf_geometry(self):
        self.dxf_source_path = None
        self.dxf_geometry = None
        self.dxf_candidate_index = 0
        self.dxf_label.setText("Файл DXF не выбран")
        self.preview_dxf_button.setEnabled(True)

    def _apply_preset(self, index: int):
        if index == 0:
            self.pallet_length.setValue(1200); self.pallet_width.setValue(800)
        elif index == 1:
            self.pallet_length.setValue(1200); self.pallet_width.setValue(1000)

    def _update_mode(self):
        rectangular = self.bundle_mode.currentData() == "rectangular"
        polygonal = self.bundle_mode.currentData() == "polygonal"
        stack = self.bundle_mode.currentData() == "polygonal_stack"
        self.support.setToolTip("Опора между слоями в обоих направлениях. Минимум 50 %."
                                if stack else "")
        mode = self.layer_mode.currentData()
        self.alternate.setVisible(mode == "auto")
        self.alternate.setEnabled(not polygonal and mode == "auto")
        self.allow_loss.setEnabled(mode == "bond" or (mode == "auto" and self.alternate.isChecked()))
        self.support.setEnabled(not polygonal)
        self.box_length.setEnabled(rectangular)
        self.box_width.setEnabled(rectangular)
        self.mirror_enabled.setVisible(not rectangular)
        self.dxf_label.setEnabled(not rectangular)
        # Импорт DXF доступен независимо от выбранного режима геометрии.
        # Проверка доступна всегда: если файл ещё не выбран, обработчик объяснит следующий шаг.
        self.import_dxf_button.setEnabled(True)
        self.preview_dxf_button.setEnabled(True)
        if hasattr(self, "calculate_button"):
            self.calculate_button.setEnabled(True)
            self.calculate_button.setToolTip("Прямоугольная укладка" if rectangular else "Рассчитать укладку импортированного DXF-контура")

    def load_project(self, project):
        dimensions = project.pallet.length_mm, project.pallet.width_mm
        self.pallet_preset.setCurrentIndex({(1200, 800): 0, (1200, 1000): 1}.get(dimensions, 2))
        self.pallet_length.setValue(project.pallet.length_mm)
        self.pallet_width.setValue(project.pallet.width_mm)
        self.base_height.setValue(project.pallet.base_height_mm)
        self.max_height.setValue(project.pallet.max_total_height_mm)
        self.max_overhang.setValue(project.pallet.max_overhang_mm)
        self.split_overhang.setChecked(project.pallet.width_overhang_mm is not None)
        self.width_overhang.setValue(project.pallet.overhang_y)
        mode_index = self.bundle_mode.findData(project.bundle.mode)
        self.bundle_mode.setCurrentIndex(mode_index if mode_index >= 0 else 1)
        self.mirror_enabled.setChecked(project.bundle.mirror_enabled)
        self.box_length.setValue(project.bundle.box_length_mm)
        self.box_width.setValue(project.bundle.box_width_mm)
        self.single_height.setValue(project.bundle.single_box_height_mm)
        self.boxes_count.setValue(project.bundle.boxes_per_bundle)
        self.box_quantity.setValue(project.box_quantity)
        self.layer_mode.setCurrentIndex(max(0, self.layer_mode.findData(project.optimization.layer_mode)))
        self.allow_loss.setChecked(project.optimization.allow_capacity_loss)
        self.alternate.setChecked(project.optimization.alternate_layers)
        self.support.setValue(project.optimization.minimum_support_percent)
        self.time_limit.setValue(project.optimization.time_limit_seconds)
        self.objective.setCurrentIndex(0 if project.optimization.objective == "max_boxes" else 1)
        self.dxf_candidate_index = project.bundle.dxf_candidate_index
        if project.bundle.dxf_source:
            self.dxf_label.setText(project.bundle.dxf_source)
        else:
            self.clear_dxf_geometry()

    def write_project(self, project):
        project.pallet.length_mm = self.pallet_length.value()
        project.pallet.width_mm = self.pallet_width.value()
        project.pallet.base_height_mm = self.base_height.value()
        project.pallet.max_total_height_mm = self.max_height.value()
        project.pallet.max_overhang_mm = self.max_overhang.value()
        project.pallet.width_overhang_mm = self.width_overhang.value() if self.split_overhang.isChecked() else None
        project.bundle.mirror_enabled = self.mirror_enabled.isChecked()
        project.bundle.mode = self.bundle_mode.currentData()
        project.bundle.box_length_mm = self.box_length.value()
        project.bundle.box_width_mm = self.box_width.value()
        project.bundle.single_box_height_mm = self.single_height.value()
        project.box_quantity = self.box_quantity.value()
        project.bundle.boxes_per_bundle = self.boxes_count.value()
        project.bundle.dxf_candidate_index = self.dxf_candidate_index
        project.optimization.layer_mode = self.layer_mode.currentData()
        project.optimization.allow_capacity_loss = self.allow_loss.isChecked()
        project.optimization.alternate_layers = self.alternate.isChecked()
        project.optimization.minimum_support_percent = self.support.value()
        project.optimization.time_limit_seconds = self.time_limit.value()
        project.optimization.objective = self.objective.currentData()
        return project


class TruckWorkspace(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        root = QHBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter)
        panel_content = QWidget(); layout = QVBoxLayout(panel_content)
        panel_scroll = QScrollArea()
        panel_scroll.setWidgetResizable(True)
        panel_scroll.setFrameShape(QScrollArea.NoFrame)
        panel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        panel_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        panel_scroll.setWidget(panel_content)
        group = QGroupBox("Параметры кузова")
        form = QFormLayout(group)
        self.length = number(13600)
        self.width = number(2450)
        self.height = number(2700)
        self.truck_form = form
        self.pallet_count = NoWheelSpinBox(); self.pallet_count.setRange(1, 1000); self.pallet_count.setValue(33)
        form.addRow("Длина", self.length); form.addRow("Ширина", self.width)
        form.addRow("Высота", self.height)
        self.gap = truck_gap()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.addRow("Расстояние между паллетами", self.gap)
        form.addRow("Паллет к загрузке", self.pallet_count)
        layout.addWidget(group)
        self.calculate = QPushButton("Рассчитать загрузку")
        self.calculate.setObjectName("primaryButton")
        self.calculate.setEnabled(False)
        self.source = QLabel()
        self.source.setWordWrap(True)
        layout.addWidget(self.source)
        layout.addWidget(self.calculate)
        self.load_warning = QLabel()
        self.load_warning.setWordWrap(True)
        self.load_warning.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.load_warning.setStyleSheet(
            "background:#fff4d6; color:#723b00; border:1px solid #d59a34; padding:10px;")
        layout.addWidget(self.load_warning)
        self.export = QAction("Схема загрузки автомобиля с 3D-видами…", self)
        self.export_card = QAction("Карта загрузки автомобиля по листам…", self)
        layout.addStretch(1)
        scene = QWidget()
        scene_layout = QVBoxLayout(scene)
        self.plan = TruckPlan()
        scene_layout.addWidget(self.plan, 4)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("background:white; padding:14px; border:1px solid #dce2e8;")
        layout.insertWidget(layout.indexOf(self.load_warning), self.summary)
        splitter.addWidget(panel_scroll); splitter.addWidget(scene); splitter.setSizes([360, 900])

        self.loaded_pallet = None
        for field in (self.length, self.width, self.height, self.gap, self.pallet_count):
            field.valueChanged.connect(self.clear_result)
        self.set_loaded_pallet(None)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self, self.show_report)

    def show_report(self):
        if not self.isVisible() or not self.export.isEnabled() or self.preview_attempted:
            return
        from gui.truck_export import truck_overview
        self.preview_attempted = True
        rects = []
        try:
            image = truck_overview(self.window(), pallet_rect=rects.append)
            self.plan.show_report(image, rects)
        except Exception as exc:
            self.summary.setText(self.summary.text() + f"\nНе удалось показать 3D-схему: {exc}")

    def set_loaded_pallet(self, pallet):
        self.box_order = None
        self.mixed_source = False
        self.order_loads = ()
        self.truck_form.setRowVisible(self.pallet_count, False)
        self.loaded_pallet = pallet
        self.calculate.setEnabled(pallet is not None)
        if pallet is None:
            self.source.setText("Рассчитайте или примените схему на вкладке «Паллетизация» или «Сборный груз».")
        else:
            self.source.setText(f"Выбранная паллета с грузом: {pallet.length_mm:.2f} × "
                                f"{pallet.width_mm:.2f} × {pallet.height_mm:.2f} мм\n"
                                f"Коробок на паллете: {pallet.boxes}")
        self.clear_result()

    def set_mixed_loads(self, loads, auto):
        self.set_loaded_pallet(loads[0])
        self.mixed_source = True
        if auto:
            self.truck_form.setRowVisible(self.pallet_count, True)
            self.source.setText("Сборный груз · автоподбор" + "\n" + self.source.text())
            return
        self.order_loads = tuple(loads)
        self.truck_form.setRowVisible(self.pallet_count, False)
        self.source.setText(f"Сборный груз · паллет: {len(loads)}\n"
                            f"Коробок: {sum(p.boxes for p in loads)}\n"
                            f"Высота: {min(p.height_mm for p in loads):g}–"
                            f"{max(p.height_mm for p in loads):g} мм")

    def clear_result(self):
        self.result = None
        self.preview_attempted = False
        self.export.setEnabled(False)
        self.export_card.setEnabled(False)
        self.plan.draw(self.length.value(), self.width.value())
        self.load_warning.clear()
        self.load_warning.hide()
        self.summary.setText("Загрузка не рассчитана.")

    def partial_load_text(self, result):
        if not result.remaining or (self.box_order and not self.box_order.quantity):
            return ""
        count = len(result.placements)
        if self.box_order:
            remaining_boxes = self.box_order.quantity - result.boxes
        elif self.order_loads:
            remaining_boxes = sum(load.boxes for load in self.order_loads) - result.boxes
        else:
            remaining_boxes = result.remaining * self.loaded_pallet.boxes
        lines = ["Внимание! Не весь заказ поместился в машину.",
                 f"Загружено паллет: {count} из {count + result.remaining}",
                 f"Загружено коробок: {result.boxes}",
                 f"Осталось паллет: {result.remaining} · коробок: {remaining_boxes}"]
        if result.notice:
            lines.append(result.notice)
        # Keep the original order numbers, including gaps due to height exclusions.
        numbers = sorted(result.numbers) if result.numbers else range(1, count + 1)
        if numbers:
            ranges = []
            start = end = numbers[0]
            for number in numbers[1:]:
                if number != end + 1:
                    ranges.append(str(start) if start == end else f"{start}–{end}")
                    start = number
                end = number
            ranges.append(str(start) if start == end else f"{start}–{end}")
            lines.append("Номера загруженных паллет: " + ", ".join(ranges))
        return "\n".join(lines)

    def show_layout(self, result):
        self.result = result
        self.preview_attempted = False
        self.export.setEnabled(bool(result.placements))
        self.export_card.setEnabled(bool(result.placements))
        self.plan.draw(self.length.value(), self.width.value(), result.placements, result.numbers)
        warning = self.partial_load_text(result)
        self.load_warning.setText(warning)
        self.load_warning.setVisible(bool(warning))
        rest = "" if self.box_order and not self.box_order.quantity else f" · Осталось: {result.remaining}"
        text = (f"Загружено паллет: {len(result.placements)}{rest}\n"
                f"Загружено коробок: {result.boxes}\n"
                f"Занято на полу: {result.area_mm2 / 1_000_000:.2f} м² ({result.fill_percent:.1f} %)")
        if self.box_order:
            quantity = self.box_order.quantity
            if quantity:
                text += f"\nЗаказано коробок: {quantity} · Осталось коробок: {quantity-result.boxes}"
                if result.placements and quantity == result.boxes:
                    text += f"\nНа последней паллете: {self.box_order.last.boxes} коробок"
        if result.notice:
            text += "\n" + result.notice
        self.summary.setText(text)
        self.show_report()

    def load_project(self, project):
        self.length.setValue(project.truck.length_mm)
        self.width.setValue(project.truck.width_mm)
        self.height.setValue(project.truck.height_mm)
        self.gap.setValue(project.truck.gap_mm)
        self.pallet_count.setValue(project.truck.pallet_count)

    def write_project(self, project):
        project.truck.length_mm = self.length.value()
        project.truck.width_mm = self.width.value()
        project.truck.height_mm = self.height.value()
        project.truck.gap_mm = self.gap.value()
        project.truck.pallet_count = self.pallet_count.value()
        return project
