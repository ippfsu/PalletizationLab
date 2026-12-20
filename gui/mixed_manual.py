"""Top view of the selected elevation of a mixed pallet."""

from collections import Counter

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QBrush, QColor, QPen
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton, QInputDialog

from geometry.manual_validation import collision_zone
from gui.manual_layer_dialog import InfoLabel, ManualLayerDialog, ToolRow, outline_path
from gui.workspace import NoWheelComboBox
from models.kits import incomplete, requirements
from models.mixed_manual import MixedLayer, Piece, excess
from visualization.pallet_scene import mixed_color


class MixedDialog(ManualLayerDialog):
    def __init__(self, project, positions, parent=None, *, reserved=None, previous=None):
        self.reserved = reserved or Counter()
        layer = MixedLayer(project, positions, previous=previous or Counter())
        # Resolve files before interactive edits so missing DXFs fail at open.
        for i in range(len(project.order)):
            layer.active_item = i
            _ = layer.envelope
            layer.profile(Piece(0, 0, item=i))
        layer.active_item = 0
        super().__init__(layer, parent)
        self.setWindowTitle("Ручная смешанная раскладка — вид сверху")
        bar = ToolRow()
        self.editor_layout.insertLayout(0, bar)
        notice = QLabel("После применения сохраните проект (Ctrl+S). Пересчёт или изменение заказа заменит раскладку.")
        notice.setWordWrap(True)
        self.editor_layout.insertWidget(1, notice)
        self.repeat = QCheckBox("Повторить на всех уровнях текущей паллеты")
        self.repeat.setChecked(True)
        self.repeat_order = QCheckBox("Повторить на всех уровнях и паллетах заказа")
        self.repeat_order.setChecked(True)
        self.repeat_order.setToolTip("Пересчитать весь заказ по выбранному слою.")
        self.editor_layout.insertWidget(2, self.repeat)
        self.repeat_note = InfoLabel()
        self.editor_layout.insertWidget(3, self.repeat_order)
        self.editor_layout.insertWidget(4, self.repeat_note)
        self.repeat.toggled.connect(self.limit_repeat)
        self.repeat_order.toggled.connect(self.update_note)
        self.repeat.toggled.connect(self.update_levels)
        self.types = NoWheelComboBox()
        self.level = NoWheelComboBox()
        for combo in (self.types, self.level):
            combo.setSizeAdjustPolicy(NoWheelComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.types.setMinimumContentsLength(32)
        self.level.setMinimumContentsLength(22)
        for i, row in enumerate(project.order):
            b = row.bundle
            self.types.addItem(f"{i+1}. {row.name} · гр. {row.group} · {b.box_length_mm:g} × "
                               f"{b.box_width_mm:g} × {b.bundle_height_mm:g} мм")
            if row.kit:
                self.types.setItemText(i, self.types.itemText(i) + f" · комплект №{row.kit}")
            self.types.setItemData(i, QColor(mixed_color(i)), Qt.ItemDataRole.BackgroundRole)
        self.types.setToolTip(self.types.currentText())
        self.types.currentTextChanged.connect(self.types.setToolTip)
        bar.first.addWidget(QLabel("Тип пачки"))
        bar.first.addWidget(self.types, 1)
        bar.second.addWidget(QLabel("Основание от пола, мм"))
        bar.second.addWidget(self.level)
        self.copy_level = QPushButton("На уровень…")
        self.copy_level.setToolTip("Скопировать выделение или весь слой. Отключите повтор.")
        self.copy_level.clicked.connect(self.choose_destination)
        bar.second.addWidget(self.copy_level)
        self.level.currentIndexChanged.connect(self.change_level)
        self.types.currentIndexChanged.connect(self.choose_type)
        self.update_levels()

    def choose_destination(self):
        heights = [z for z in self.layer.levels() if z != self.layer.z]
        labels = [f"{i+1}. {z:g} мм" for i, z in enumerate(heights)]
        label, ok = QInputDialog.getItem(self, "Копирование", "Основание от пола", labels, 0, False)
        if ok:
            self.copy_to(heights[labels.index(label)])

    def copy_to(self, z):
        source = [self.layer.placements[i] for i in sorted(self.selection)] if self.selection else list(self.layer.placements)
        self.layer.z = z
        self.pending = self.selected = None
        self.remember()
        start = len(self.layer.placements)
        self.layer.placements.extend(source)
        self.selection = set(range(start, start+len(source)))
        self.refresh_after_edit("Пачки скопированы.")

    def limit_repeat(self, checked):
        if not checked:
            self.repeat_order.setChecked(False)
        self.repeat_order.setEnabled(checked)

    def update_note(self):
        self.copy_level.setEnabled(not self.repeat.isChecked() and bool(self.layer.placements))
        if not self.repeat.isChecked():
            text = "Изменится только текущая паллета. Уровни редактируются независимо."
        elif not self.layer.placements:
            text = "Слой пуст. Для повтора выберите заполненный уровень или добавьте пачки."
        else:
            text = f"Слой на высоте {self.layer.z:g} мм заменит прежнюю схему начиная с настила."
            text += (" Будет пересчитан весь заказ." if self.repeat_order.isChecked()
                     else " Изменится только текущая паллета. Остальные паллеты сохранятся.")
        groups = requirements(self.layer.project)
        unbalanced = []
        if groups and not (self.repeat.isChecked() and self.layer.placements):
            counts = Counter(piece.item for group in self.layer.groups.values() for piece in group)
            missing = list(incomplete(groups, counts))
            if missing:
                text += " Неполные комплекты: " + ", ".join(f"№{k}" for k in missing)
            unbalanced = [k for k in missing if all(self.layer.project.order[i].per_kit == 0
                                                   for i in groups[k])]
            if unbalanced:
                text += ". Для «Макс» выровняйте количество пачек каждой позиции на паллете."
        pieces = (self.layer.placements if self.repeat.isChecked() and self.layer.placements
                  else [p for level in self.layer.groups.values() for p in level])
        conflict = len({self.layer.project.order[p.item].group for p in pieces}) > 1
        if conflict:
            text += " На паллете разрешена только одна группа."
        repeat = self.repeat.isChecked() and bool(self.layer.placements)
        report = self.layer.validate(repeat)
        z = self.layer.project.pallet.base_height_mm if repeat else self.layer.z
        self.report, self.report_z = report, z
        self.invalid = {i for level, i in report.invalid if level == z}
        if not repeat:
            counts = self.reserved + Counter(p.item for p in pieces)
            over = excess(self.layer.project, counts)
            if over:
                report.add("Сверх заказа: " + over)
        if report.minimum and not report.errors:
            percent, height = report.minimum
            text += (f" Минимальная опора {percent:.2f}% на высоте {height:g} мм"
                     f" при требуемых {self.layer.project.optimization.minimum_support_percent:g}%.")
        extra = []
        if conflict:
            extra.append("На паллете есть пачки из разных групп.")
        if unbalanced:
            extra.append("Выровняйте количество пачек в комплекте «Макс».")
        self.apply_button.setEnabled(not extra and not report.errors)
        self.update_warning(self.layer.project.optimization.minimum_support_percent, extra)
        self.apply_button.setText("Пересчитать весь заказ по слою" if repeat and self.repeat_order.isChecked()
                                  else "Повторить на текущей паллете" if repeat else "Применить к текущей паллете")
        self.repeat_note.setText(text)
        self.status.setText(self.edit_message)
        self.redraw()

    def update_levels(self):
        self.update_note()
        with QSignalBlocker(self.level):
            self.level.clear()
            for z in self.layer.levels():
                count = len(self.layer.groups.get(z, []))
                self.level.addItem(f"Слой {self.level.count()+1} · {z:g} мм · {count} шт.", z)
                if z == self.layer.z:
                    self.level.setCurrentIndex(self.level.count()-1)

    def change_level(self, index):
        self.layer.z = self.level.itemData(index)
        self.selected = self.pending = None
        self.refresh_after_edit("Серым показаны пачки снизу.")
        if self.level.hasFocus():
            self._reveal_control(self.level)

    def choose_type(self, index):
        self.layer.active_item = index
        self.redraw()
        if self.pending:
            self.start_placement(False)

    def start_placement(self, rotated):
        self.pending = Piece(0, 0, rotated, self.types.currentIndex())
        self.status.setText("Щёлкните в точке нижнего левого угла габаритов новой пачки.")

    def duplicate(self):
        if len(self.selection) > 1:
            return super().duplicate()
        piece = self.layer.placements[self.selected]
        self.types.setCurrentIndex(piece.item)
        self.pending = piece
        self.status.setText("Щёлкните в точке нижнего левого угла копии.")

    def zone(self, piece, shape):
        bounds = self.layer.project.order[piece.item].bundle.mode == "dxf_bounds"
        return collision_zone(shape, bounds)

    def obstacles(self, piece, excluded, region=None):
        result = super().obstacles(piece, excluded, region)
        if not self.repeat.isChecked():
            bottom = self.layer.z
            top = self.layer.top(bottom, piece)
            for z, group in self.layer.groups.items():
                if z != bottom and z < top - 1e-8:
                    result.extend(self.zone(p, self.layer.profile(p)) for p in group
                                  if self.layer.top(z, p) > bottom + 1e-8)
        return result

    def context_bounds(self):
        return (shape.bounds for shape in self.layer.context())

    def upper_shapes(self):
        for z in sorted(self.layer.groups):
            if z > self.layer.z and self.layer.groups[z]:
                for p in self.layer.groups[z]:
                    yield self.layer.profile(p)
                break

    def describe_selection(self):
        text = super().describe_selection()
        if not text:
            return ""
        i = self.layer.placements[self.selected].item
        row = self.layer.project.order[i]
        text = f"Поз. {i+1} · {row.name} · " + text
        short = self.layer.placements[self.selected].short_boxes
        if short:
            text += f" · Неполная пачка, {short} кор., {row.bundle.height_for(short):g} мм. Сверху не ставить."
        if not self.layer.project.auto_quantity and not self.repeat.isChecked():
            count = self.reserved[i] + sum(p.item == i for level in self.layer.groups.values() for p in level)
            boxes = row.boxes_for(count)
            target = row.boxes_for(row.quantity)
            text += f" · Заказ {target} кор. · размещено {boxes} · осталось {max(0, target-boxes)}"
        return text

    def draw_context(self, scene):
        pen = QPen(QColor("#858d95"))
        pen.setCosmetic(True)
        for shape in self.layer.context():
            scene.addPath(outline_path(shape), pen, QBrush(QColor("#cdd2d7")))

    def fill_color(self, placement, selected):
        color = QColor(mixed_color(placement.item))
        return color.darker(125) if selected else color

    def update_validation(self):
        if hasattr(self, "level"):
            self.update_levels()
        else:
            self.redraw()
