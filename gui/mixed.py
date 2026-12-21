from collections import Counter
from copy import deepcopy
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QCheckBox,
                               QLabel, QTableWidget, QTableWidgetItem, QMessageBox,
                               QAbstractItemView, QSplitter)
from PySide6.QtCore import Qt

from storage.results import inputs, read_mixed
from gui.workspace import ALTERNATE_TIP, LOSS_TIP, NoWheelComboBox, NoWheelSpinBox, layer_modes, number
from gui.mixed_manual import MixedDialog
from models.kits import incomplete, requirements
from models.mixed_manual import MixedLayer, excess
from models.project import GroupLimits, OrderItem
from optimization.balance import Balance
from optimization.mixed import pack, repeat_layer, repeat_current
from optimization.truck import mixed_load
from optimization.mixed_support import MaterialSupport
from optimization.short_bundles import CoveredBundle, assign
from reports.data import mixed_composition
from visualization.pallet_scene import mixed_color, mixed_scene
from visualization.viewport import Viewport


class MixedPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Задайте паллету и пачку на вкладке «Паллетизация», затем добавьте пачку в заказ. "
                                "Для изменения размеров замените строку текущей пачкой."))
        tip = QLabel("Высота и свесы меняются для всей группы. Группы укладываются раздельно. Комплекты действуют внутри группы. "
                     "«Макс» — поровну на каждой паллете. Для другой пропорции укажите числа.")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        settings = QHBoxLayout()
        layout.addLayout(settings)
        settings.addWidget(QLabel("Способ формирования слоёв"))
        self.layer_mode = layer_modes()
        settings.addWidget(self.layer_mode)
        self.alternate = QCheckBox("Чередовать слои")
        self.alternate.setChecked(window.pallet_page.alternate.isChecked())
        self.alternate.setToolTip(ALTERNATE_TIP)
        settings.addWidget(self.alternate)
        self.allow_loss = QCheckBox("Допускать снижение вместимости ради перевязки")
        self.allow_loss.setToolTip(LOSS_TIP)
        settings.addWidget(self.allow_loss)
        settings.addStretch()
        page = window.pallet_page
        self.layer_mode.currentIndexChanged.connect(page.layer_mode.setCurrentIndex)
        page.layer_mode.currentIndexChanged.connect(self.layer_mode.setCurrentIndex)
        self.alternate.toggled.connect(page.alternate.setChecked)
        page.alternate.toggled.connect(self.alternate.setChecked)
        self.allow_loss.toggled.connect(page.allow_loss.setChecked)
        page.allow_loss.toggled.connect(self.allow_loss.setChecked)

        def sync_mode():
            self.alternate.setVisible(page.layer_mode.currentData() == "auto")
            self.allow_loss.setEnabled(page.allow_loss.isEnabled())

        page.layer_mode.currentIndexChanged.connect(sync_mode)
        page.alternate.toggled.connect(sync_mode)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        for label, fn in [("Добавить пачку", self.add), ("Заменить", lambda: self.add(True)),
                          ("Дублировать", self.duplicate), ("Удалить", self.remove),
                          ("Рассчитать заказ", self.calculate)]:
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, callback=fn: callback())
            bar.addWidget(button)
        self.auto = QCheckBox("Автоподбор по паллете на группу")
        self.auto.setToolTip(
            "Для каждой группы программа подбирает полные пачки,\n"
            "чтобы максимально заполнить одну паллету.\n"
            "Количество коробок в заказе при этом не учитывается.\n"
            "Чтобы рассчитать точный заказ, снимите флажок."
        )
        self.auto.toggled.connect(self.toggle)
        bar.addWidget(self.auto)
        self.selector = NoWheelSpinBox()
        self.selector.setPrefix("Паллета ")
        self.selector.setMinimum(1)
        self.selector.setKeyboardTracking(False)
        self.selector.valueChanged.connect(self.select)
        self.ranges = NoWheelComboBox()
        self.ranges.setMinimumContentsLength(15)
        self.ranges.currentIndexChanged.connect(self.choose_range)
        bar.addWidget(self.ranges)
        self.info = QLabel()
        status = QHBoxLayout()
        layout.addLayout(status)
        edit = QPushButton("Ручная раскладка")
        edit.clicked.connect(self.edit)
        self.selector.setToolTip("Выберите конкретную паллету для просмотра или ручного изменения.")
        status.addWidget(self.selector)
        status.addWidget(edit)
        self.export_card = QPushButton("Карта сборной паллеты (PNG)…")
        self.export_card.setToolTip("Состав всей выбранной паллеты и схема выбранного уровня.")
        self.export_card.clicked.connect(self.export_selected)
        status.addWidget(self.export_card)
        self.export_steps = QPushButton("Шаги укладки (PNG)…")
        self.export_steps.clicked.connect(self.export_sequence)
        status.addWidget(self.export_steps)
        self.repeat_saved = QPushButton("Повторить сохранённый слой")
        self.repeat_saved.clicked.connect(self.apply_template)
        status.addWidget(self.repeat_saved)
        status.addWidget(self.info, 1)
        split = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(split)
        self.info.setWordWrap(True)
        self.table = QTableWidget(0, 17)
        # Logical pixels follow Qt screen scaling without a second point-to-DPI conversion.
        self.table.setStyleSheet("QWidget { font-family: 'Segoe UI'; font-size: 13px; }")
        self.table.horizontalHeader().setMinimumSectionSize(42)
        self.table.setHorizontalHeaderLabels(["Название", "Источник", "Д × Ш × В, мм", "Заказ,\nпачек",
                                              "На\nпаллете", "Всего\nуложено", "Остаток",
                                              "Комплект\n№", "Пачек в\nкомплекте", "Группа",
                                              "Заказ,\nкоробок", "Уложено\nкоробок", "Геометрия",
                                              "Макс. высота,\nмм", "Свес Д,\nмм", "Свес Ш,\nмм", "По осям"])
        header = self.table.horizontalHeader()
        header.moveSection(7, 4)
        header.moveSection(8, 5)
        header.moveSection(9, 3)
        header.moveSection(10, 4)
        header.moveSection(12, 1)
        for col in range(13, 17):
            header.moveSection(header.visualIndex(col), header.visualIndex(9) + col-12)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.itemChanged.connect(self.rename)
        split.addWidget(self.table)
        self.view = Viewport(png_preview=True)
        split.addWidget(self.view)
        split.setSizes([200, 500])

    def load(self):
        project = self.window.project
        self.rows = project.order
        page = self.window.pallet_page
        limits = GroupLimits(page.max_height.value(), page.max_overhang.value(),
                             page.width_overhang.value() if page.split_overhang.isChecked() else None)
        for row in self.rows:
            project.group_limits.setdefault(str(row.group), limits)
        with QSignalBlocker(self.auto):
            self.auto.setChecked(self.window.project.auto_quantity)
        self.refresh()

    def toggle(self, checked):
        self.window.project.auto_quantity = checked
        self.refresh()

    def rename(self, cell):
        if cell.column() == 0:
            row = self.rows[cell.row()]
            row.name = cell.text().strip() or row.name
            with QSignalBlocker(self.table):
                cell.setText(row.name)

    def add(self, replace=False, *, from_pallet=False):
        idx = self.table.currentRow()
        if replace and idx < 0:
            return
        project = self.window._collect_from_widgets()
        b = deepcopy(project.bundle)
        name = f"Пачка {len(self.rows)+1}"
        if b.mode == "rectangular":
            b.dxf_source = None
        else:
            page = self.window.pallet_page
            if page.dxf_geometry is None:
                QMessageBox.warning(self, "Заказ", "Сначала импортируйте DXF.")
                return
            b.dxf_source = self.window.dxf_path or page.dxf_source_path
            name = Path(b.dxf_source).stem
            x, y, X, Y = page.dxf_geometry.bounds
            b.box_length_mm, b.box_width_mm = X-x, Y-y
        if replace:
            row = self.rows[idx]
            row.bundle = b
            if row.box_quantity:
                row.set_boxes(row.box_quantity)
        else:
            defaults = self.window.row_defaults
            row = OrderItem(name, 1 if from_pallet else defaults["quantity"], b,
                            defaults["kit"], defaults["per_kit"])
            if project.box_quantity:
                row.set_boxes(project.box_quantity)
            limits = project.pallet.limits()
            used = {r.group for r in self.rows}
            matches = [g for g in used if project.group_pallet(g).limits() == limits]
            if matches:
                row.group = min(matches)
            else:
                row.group = next(g for g in range(1, 1000001) if g not in used)
                project.group_limits[str(row.group)] = limits
            self.rows.append(row)
            if from_pallet:
                self.auto.setChecked(False)
                self.window.statusBar().showMessage(
                    f"В сборный груз добавлено · {name} · пачек {row.quantity} · "
                    f"коробок {row.boxes_for(row.quantity)} · группа № {row.group} · всего позиций {len(self.rows)}")
        self.refresh()

    def duplicate(self):
        idx = self.table.currentRow()
        if idx >= 0:
            row = deepcopy(self.rows[idx])
            row.name += " (копия)"
            self.rows.append(row)
            self.refresh()

    def remove(self):
        idx = self.table.currentRow()
        if idx >= 0:
            self.rows.pop(idx)
            self.refresh()

    def cell(self, i, j, text):
        cell = QTableWidgetItem(str(text))
        if j:
            cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
        else:
            cell.setBackground(QColor(mixed_color(i)))
            cell.setForeground(QColor("black"))
        cell.setToolTip(str(text))
        self.table.setItem(i, j, cell)

    def refresh(self):
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            self.table.setRowCount(len(self.rows))
            for i, row in enumerate(self.rows):
                b = row.bundle
                self.cell(i, 0, row.name)
                source = (f"{Path(b.dxf_source).name} · контур №{b.dxf_candidate_index+1}"
                          if b.dxf_source else "Прямоугольник")
                self.cell(i, 1, source)
                self.cell(i, 2, f"{b.box_length_mm:g} × {b.box_width_mm:g} × {b.bundle_height_mm:g}")
                mode = NoWheelComboBox()
                source = self.window.pallet_page.bundle_mode
                for index in range(source.count()):
                    if b.dxf_source or source.itemData(index) == "rectangular":
                        mode.addItem(source.itemText(index), source.itemData(index))
                mode.setCurrentIndex(max(0, mode.findData(b.mode)))
                mode.setEnabled(bool(b.dxf_source))
                mode.setToolTip("Способ укладки этой позиции" if b.dxf_source else
                                "Для расчёта по DXF импортируйте контур в «Паллетизации» и нажмите «Заменить».")
                mode.currentIndexChanged.connect(partial(self.change_geometry, row, mode))
                self.table.setCellWidget(i, 12, mode)
                qty = NoWheelSpinBox()
                qty.setRange(1, 2147483647)
                qty.setToolTip("Изменение числа пачек пересчитает заказ в полных пачках.")
                qty.setValue(row.quantity)
                qty.valueChanged.connect(partial(self.change_quantity, i, row))
                self.table.setCellWidget(i, 3, qty)
                group = NoWheelSpinBox()
                group.setRange(1, 1000000)
                group.setKeyboardTracking(False)
                group.setValue(row.group)
                group.valueChanged.connect(partial(self.change_group, row))
                self.table.setCellWidget(i, 9, group)
                for col in (13, 14, 15):
                    field = number(1)
                    field.setSuffix("")
                    if col != 13:
                        field.setMinimum(-100000)
                    field.setKeyboardTracking(False)
                    field.setToolTip("Для всей группы. Высота включает основание. Отрицательный свес задаёт отступ.")
                    field.valueChanged.connect(partial(self.change_limits, i))
                    self.table.setCellWidget(i, col, field)
                separate = QCheckBox()
                separate.setToolTip("Раздельные свесы по осям паллеты для всех позиций группы")
                separate.toggled.connect(partial(self.change_limits, i))
                self.table.setCellWidget(i, 16, separate)
                self.show_limits(i)
                self.cell(i, 10, row.boxes_for(row.quantity))
                kit = NoWheelSpinBox()
                kit.setRange(0, 1000000)
                kit.setSpecialValueText("Нет")
                kit.setToolTip("Одинаковые номера связывают позиции. 0 — без связи.")
                kit.setValue(row.kit)
                units = NoWheelSpinBox()
                units.setRange(0, 1000000)
                units.setSpecialValueText("Макс")
                units.setToolTip("Макс — по одной пачке этой позиции на каждый полный комплект. Лишние пачки остаются в остатке.")
                units.setValue(row.per_kit)
                units.setEnabled(bool(row.kit))
                kit.valueChanged.connect(partial(self.change_kit, row, units))
                units.valueChanged.connect(partial(self.change_units, row))
                self.table.setCellWidget(i, 7, kit)
                self.table.setCellWidget(i, 8, units)
            self.table.setColumnHidden(10, self.auto.isChecked())
            self.table.setColumnHidden(3, self.auto.isChecked())
            self.table.setColumnHidden(6, self.auto.isChecked())
            self.table.resizeColumnsToContents()
            # Some Qt backends report an oversized sizeHint even for short text.
            # Users can still widen individual columns after the initial sizing.
            caps = (106, 200, 150, 94, 78, 82, 78, 90, 100, 78, 88, 88, 248,
                    110, 100, 100, 76)
            for col, cap in enumerate(caps):
                if not self.table.isColumnHidden(col):
                    self.table.setColumnWidth(col, min(cap, self.table.columnWidth(col)))
        self.reset_result()

    def change_geometry(self, row, mode, index):
        row.bundle.mode = mode.itemData(index)
        self.reset_result()

    def change_kit(self, row, units, value):
        row.kit = value
        units.setEnabled(bool(value))
        self.reset_result()

    def change_units(self, row, value):
        row.per_kit = value
        self.reset_result()

    def show_limits(self, index):
        deck = self.window.project.group_pallet(self.rows[index].group)
        split = deck.width_overhang_mm is not None
        for col, value in enumerate((deck.max_total_height_mm, deck.max_overhang_mm, deck.overhang_y), 13):
            field = self.table.cellWidget(index, col)
            with QSignalBlocker(field):
                field.setValue(value)
            field.setEnabled(col != 15 or split)
        check = self.table.cellWidget(index, 16)
        with QSignalBlocker(check):
            check.setChecked(split)

    def change_limits(self, index, _):
        group = self.rows[index].group
        height, x, y, split = (self.table.cellWidget(index, c) for c in range(13, 17))
        self.window.project.group_limits[str(group)] = GroupLimits(
            height.value(), x.value(), y.value() if split.isChecked() else None)
        for i, row in enumerate(self.rows):
            if row.group == group:
                self.show_limits(i)
        self.reset_result()

    def change_group(self, row, value):
        project = self.window.project
        if not any(other.group == value for other in self.rows):
            project.group_limits[str(value)] = project.group_pallet(row.group).limits()
        row.group = value
        self.show_limits(next(i for i, other in enumerate(self.rows) if other is row))
        self.reset_result()

    def change_quantity(self, i, row, value):
        row.quantity = value
        row.box_quantity = 0
        self.cell(i, 10, row.boxes_for(value))
        self.reset_result()

    def export_sequence(self):
        from gui.pallet_export import steps_dialog
        steps_dialog(self)

    def export_selected(self):
        from gui.pallet_export import mixed_dialog
        mixed_dialog(self)

    # Default item data holds pallet ranges used by batch export.
    GROUP_ROLE = Qt.ItemDataRole.UserRole + 1

    def add_group_choice(self, group, span=None):
        self.ranges.addItem(f"Группа № {group}", span)
        self.ranges.setItemData(self.ranges.count() - 1, group, self.GROUP_ROLE)

    def reset_result(self):
        self.export_card.setEnabled(False)
        self.export_steps.setEnabled(False)
        if self.window.truck_page.mixed_source:
            self.window.truck_page.set_loaded_pallet(None)
        self.pallets = []
        self.blocked = ""
        self.template = ()
        self.repeat_saved.hide()
        self.selector.hide()
        auto = self.auto.isChecked()
        self.ranges.setAccessibleName("Выбор группы" if auto else "Выбор паллеты")
        self.ranges.setPlaceholderText("Выберите группу" if auto else "Выберите паллету")
        self.ranges.setToolTip("Выберите группу для просмотра после расчёта. Рассчитываются все группы."
                               if auto else "Выберите паллету или диапазон одинаковых паллет.")
        with QSignalBlocker(self.ranges):
            selected = self.ranges.currentData(self.GROUP_ROLE)
            self.ranges.clear()
            if auto:
                groups = sorted({row.group for row in self.rows})
                for group in groups:
                    self.add_group_choice(group)
                if groups:
                    self.ranges.setCurrentIndex(groups.index(selected) if selected in groups else 0)
        self.ranges.setEnabled(self.ranges.count() > 1)
        self.info.setToolTip("")
        self.info.setText("Для позиций с DXF выберите способ укладки в столбце «Геометрия».")
        for i in range(len(self.rows)):
            for j in (4, 5, 6, 11):
                self.cell(i, j, "—")
        if self.view.full_scene is not None:
            self.view.clear_layout()

    def calculate(self):
        if not self.rows:
            QMessageBox.information(self, "Заказ", "Добавьте хотя бы одну пачку.")
            return
        project = deepcopy(self.window._collect_from_widgets())

        self.run_layout(project, partial(pack, project), preview_group=self.ranges.currentData(self.GROUP_ROLE))

    def edit(self):
        if not self.rows:
            QMessageBox.information(self, "Заказ", "Добавьте хотя бы одну пачку.")
            return
        project = deepcopy(self.window._collect_from_widgets())
        number = self.selector.value() if self.pallets else 1
        pallets = list(self.pallets) or [[]]
        try:
            if self.pallets and inputs(project, mixed=True) != self.input_key:
                raise ValueError("Исходные данные изменились. Пересчитайте заказ.")
            reserved = Counter(pos.item for n, pallet in enumerate(pallets, 1)
                               if n != number for pos in pallet)
            previous = Counter(pos.item for pallet in pallets[:number-1] for pos in pallet)
            dialog = MixedDialog(project, pallets[number-1], self, reserved=reserved, previous=previous)
            dialog.setWindowTitle(f"Ручная раскладка · паллета № {number}")
            defaults = self.window.row_defaults
            dialog.repeat.setChecked(defaults["repeat_current"])
            dialog.repeat_order.setChecked(defaults["repeat_current"] and defaults["repeat"])
        except Exception as error:
            QMessageBox.warning(self, "Ошибка чтения пачки", str(error))
            return
        if not dialog.exec():
            return
        if dialog.repeat.isChecked() and dialog.layer.placements:
            template = tuple(replace(piece, short_boxes=0) for piece in dialog.layer.placements)
            if dialog.repeat_order.isChecked():
                self.run_layout(project, partial(repeat_layer, project, template), template=template)
            else:
                calculate = partial(repeat_current, project, pallets, number, template)
                self.run_layout(project, calculate, number=number, template=self.template, local_edit=True)
            return
        pallets[number-1] = dialog.layer.positions()
        if not pallets[number-1]:
            pallets.pop(number-1)
            number = max(1, min(number, len(pallets)))
        self.run_layout(project, None, pallets, number, template=self.template)

    def apply_template(self):
        project = deepcopy(self.window._collect_from_widgets())
        self.run_layout(project, partial(repeat_layer, project, self.template), template=self.template)

    def restore(self):
        project = deepcopy(self.window.project)
        pallets, template, contacts, data = read_mixed(project)
        self.run_layout(project, None, pallets, data["number"], template=template,
                        restored=data, saved_contacts=contacts)

    def run_layout(self, project, calculate, edited=None, number=1, *, template=(),
                   restored=None, saved_contacts=None, local_edit=False, preview_group=None):
        prior_pallets = self.pallets or [[]]

        def prepare(result, *, control):
            pallets = list(edited if edited is not None else result[0])
            local = local_edit or edited is not None
            manual = restored is None and (local or bool(template))
            if manual:
                over = excess(project, Counter(p.item for pallet in pallets for p in pallet))
                if over:
                    raise ValueError("Сверх заказа: " + over)
            verified = set()
            shapes = {}
            counts = Counter()
            loads = []
            support = MaterialSupport(project, control)
            balance = Balance(project, control)
            measurements = []
            contacts = []
            below = []
            groups = requirements(project)
            broken = set()
            ranges = []
            blocked = ""
            previous = None
            for number_in_order, pallet in enumerate(pallets, 1):
                control.checkpoint()
                changed = local_edit and pallet != prior_pallets[number_in_order-1]
                if edited is not None:
                    try:
                        pallet = assign(project, pallet, counts, control.checkpoint)
                    except CoveredBundle as exc:
                        if restored is None:
                            raise ValueError(f"Паллета № {number_in_order}. {exc}") from exc
                        # Preserve the old drawing for inspection, never ship it as a valid result.
                        blocked = blocked or (f"Паллета № {number_in_order}. {exc} "
                                              "Исправьте раскладку или пересчитайте заказ.")
                    changed = pallet != pallets[number_in_order-1]
                    pallets[number_in_order-1] = pallet
                if manual and (not local or changed or number_in_order == number):
                    signature = tuple(pallet)
                    if signature not in verified:
                        layer = MixedLayer(project, pallet)
                        layer.shapes = shapes
                        report = layer.validate(checkpoint=control.checkpoint)
                        if report.errors:
                            raise ValueError(f"Паллета № {number_in_order}. {report.message()}")
                        verified.add(signature)
                loads.append(mixed_load(project, pallet, control=control, prior_counts=counts))
                per_pallet = Counter(pos.item for pos in pallet)
                # The last short bundle can share the geometry of a full one.
                boxes = mixed_composition(project, per_pallet, counts)
                signature = Counter(pallet), boxes
                if signature == previous:
                    ranges[-1] = (ranges[-1][0], number_in_order)
                else:
                    ranges.append((number_in_order, number_in_order))
                if saved_contacts is not None:
                    contact = saved_contacts[len(contacts)]
                else:
                    contact = contacts[-1] if signature == previous else support.minimum(pallet)
                previous = signature
                contacts.append(contact)
                measurements.append(balance.metrics(pallet))
                if contact and contact[0] <= 0:
                    blocked = blocked or f"Паллета № {number_in_order}. Нет опоры на высоте {contact[1]:g} мм."
                elif contact and contact[0]*100 + 1e-7 < project.optimization.minimum_support_percent:
                    below.append(len(loads))
                broken.update(incomplete(groups, per_pallet))
                counts.update(per_pallet)
            selected = number
            if preview_group is not None:
                selected = next((i for i, pallet in enumerate(pallets, 1)
                                 if project.order[pallet[0].item].group == preview_group), 1)
            scene = mixed_scene(project, pallets[selected-1], control=control) if pallets else None
            messages = []
            for key, group in groups.items():
                if key in broken:
                    messages.append(f"№{key} неполный на паллете")
                elif project.auto_quantity:
                    if not any(counts[i] for i in group):
                        messages.append(f"№{key} не размещён")
                else:
                    left = {i: max(0, project.order[i].quantity-counts[i]) for i in group}
                    if any(left.values()):
                        reason = "не удалось разместить вместе"
                        if any(left[i] < n for i, n in group.items()):
                            reason = "нет полного набора"
                        messages.append(f"№{key} — остаток {sum(left.values())} пач. ({reason})")
            return (pallets, scene, counts, loads, messages, contacts, below,
                    inputs(project, mixed=True), ranges, measurements, blocked, selected)

        def done(result, reason, prepared):
            if prepared is None:
                self.info.setText(reason)
                return
            self.reset_result()
            self.snapshot = project
            (self.pallets, scene, counts, loads, messages, self.contacts, below,
             self.input_key, ranges, self.measurements, self.blocked, number) = prepared
            self.template = template
            self.repeat_saved.setVisible(bool(template))
            self.reason = reason = restored["reason"] if restored else reason
            with QSignalBlocker(self.selector):
                self.selector.setMaximum(max(1, len(self.pallets)))
                self.selector.setValue(number)
            with QSignalBlocker(self.ranges):
                self.ranges.clear()
                for start, end in ranges:
                    if project.auto_quantity:
                        group = project.order[self.pallets[start-1][0].item].group
                        self.add_group_choice(group, (start, end))
                        continue
                    label = str(start) if start == end else f"{start}–{end}"
                    self.ranges.addItem(f"Паллета {label}", (start, end))
            self.ranges.setEnabled(len(ranges) > 1)
            self.loads = loads
            self.info.setText(f"Паллет {len(self.pallets)} · пачек {sum(counts.values())} · "
                              f"коробок {sum(load.boxes for load in loads)}   {reason}")
            if messages:
                self.info.setText(self.info.text() + "  Комплекты: " + ", ".join(messages))
            self.summary = self.info.text()
            if below:
                minimum = project.optimization.minimum_support_percent
                numbers = ", ".join(map(str, below[:10])) + ("…" if len(below) > 10 else "")
                self.summary += f"   ⚠ Опора ниже {minimum:g} % на паллетах № {numbers}"
            for i, row in enumerate(project.order):
                qty = row.quantity - counts[i]
                self.cell(i, 5, counts[i])
                self.cell(i, 11, row.boxes_for(counts[i], project.auto_quantity))
                self.cell(i, 6, qty if qty >= 0 else f"Сверх заказа: {-qty}")
            if scene:
                self.display(number, scene)
                if restored:
                    self.view.layer_selector.setValue(restored["layer"])
                if not self.blocked:
                    auto = project.auto_quantity and len({r.group for r in project.order}) == 1
                    truck = self.window.truck_page
                    truck.set_mixed_loads(loads, auto)
                    if below:
                        truck.source.setText(truck.source.text() +
                                             f"\n⚠ Опора ниже {minimum:g} % на паллетах № {numbers}. Требуется согласование.")

        self.window.start_calculation("Сборный груз", calculate, done, prepare=prepare)

    def display(self, number, scene):
        self.view.show_pallet_scene(scene)
        self.shown = number
        self.export_card.setEnabled(not self.blocked)
        self.export_steps.setEnabled(not self.blocked)
        self.sync_range()
        group = self.rows[self.pallets[number-1][0].item].group
        text = f"{self.summary}   ·   Группа №{group} · на паллете {self.loads[number-1].boxes} коробок"
        contact = self.contacts[number-1]
        if contact:
            text += f" · мин. опора по материалу {contact[0]*100:.2f} % на высоте {contact[1]:g} мм"
        offset, spread = self.measurements[number-1]
        text += f" · смещение центра объёма {offset:.1f} мм"
        if spread is not None:
            text += f" · перепад стопок {spread:.1f} мм"
        self.info.setToolTip("Смещение от центра паллеты рассчитано по фактическому объёму материала пачек. "
                             "Перепад показан для независимых стопок. Прочность и устойчивость не рассчитаны.")
        if contact and contact[0]*100 + 1e-7 < self.snapshot.optimization.minimum_support_percent:
            text = "⚠ Требуется согласование. " + text
        if self.blocked:
            text = "⚠ Только просмотр. " + self.blocked
            self.info.setToolTip(text)
        self.info.setText(text)
        counts = Counter(pos.item for pos in self.pallets[number-1])
        for i in range(len(self.rows)):
            self.cell(i, 4, counts[i])

    def sync_range(self):
        for index in range(self.ranges.count()):
            start, end = self.ranges.itemData(index)
            if start <= self.shown <= end:
                with QSignalBlocker(self.ranges):
                    self.ranges.setCurrentIndex(index)
                self.selector.setVisible(start != end)
                break

    def choose_range(self, index):
        if index >= 0 and self.pallets:
            start, _ = self.ranges.itemData(index)
            self.selector.setValue(start)

    def select(self, number, *, elevation=None):
        if not self.pallets:
            return

        def prepare(_, *, control):
            return mixed_scene(self.snapshot, self.pallets[number-1], control=control)

        def restore():
            with QSignalBlocker(self.selector):
                self.selector.setValue(self.shown)
            self.sync_range()

        restore()

        def done(_, reason, scene):
            self.display(number, scene)
            if elevation is not None:
                level = min(range(scene.layers), key=lambda i: abs(scene.elevations[i] - elevation))
                self.view.layer_selector.setValue(level + 1)
            restore()

        self.window.start_calculation("Просмотр паллеты", None, done, prepare=prepare)
