"""Top-down editing of one DXF layer."""

from collections import deque
from dataclasses import replace

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QSignalBlocker, QTimer
from PySide6.QtGui import QLinearGradient, QShortcut, QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel,
    QPushButton, QVBoxLayout, QRubberBand, QFormLayout, QScrollArea, QSizePolicy, QStackedLayout, QWidget,
)

from shapely import STRtree, affinity, box, shortest_line, get_parts

from geometry.manual_contact import first_contact
from geometry.manual_validation import collision_zone, contact_fraction, Report
from gui.workspace import NoWheelComboBox, NoWheelDoubleSpinBox, NoWheelSpinBox
from models.manual_layer import ManualLayer, ManualPlacement
from visualization.outline import outline_path
from visualization.strap import STRAP_COLOR, strap_span, straps_visible


class ToolRow(QFormLayout):
    """Keep related controls together when a row needs a second line."""

    def __init__(self):
        super().__init__()
        self.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.first = QHBoxLayout()
        self.second = QHBoxLayout()
        self.setLayout(0, QFormLayout.ItemRole.LabelRole, self.first)
        self.setLayout(0, QFormLayout.ItemRole.FieldRole, self.second)


class InfoLabel(QLabel):
    """Keep the viewport size independent of text length."""

    def __init__(self, lines=2, padding=0):
        super().__init__()
        self.lines = lines
        self.padding = padding
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setSizePolicy(policy)
        self.update_height()

    def update_height(self):
        self.setFixedHeight(self.lines * self.fontMetrics().lineSpacing() + self.padding + 2)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.FontChange:
            self.update_height()

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)


class LayerView(QGraphicsView):
    def __init__(self, editor):
        super().__init__(QGraphicsScene(editor), editor)
        self.editor = editor
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.drag_origin = None
        self.pan_origin = None
        self.frame_origin = None
        self.band = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())
        self.content = QRectF()
        self.auto_fit = True
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setToolTip("Колесо — масштаб, зажатое колесо — панорама, Home — вся схема")
        self.setMinimumSize(500, 240)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def sizeHint(self):
        # Exclude the extra panning area when measuring the scrollable editor.
        return self.minimumSize()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.auto_fit:
            self.fit_content()

    def fit_content(self):
        if self.content.isEmpty() or self.drag_origin is not None:
            return
        self.auto_fit = True
        self.fitInView(self.content, Qt.AspectRatioMode.KeepAspectRatio)
        self.centerOn(self.content.center())
        self.base_scale = self.transform().m11()
        self.editor.zoom_label.setText("100%")

    def wheelEvent(self, event):
        if self.drag_origin is not None or self.pan_origin is not None:
            return
        steps = event.angleDelta().y() / 120
        if not steps:
            return
        self.auto_fit = False
        point = event.position().toPoint()
        anchor = self.mapToScene(point)
        zoom = self.transform().m11() / self.base_scale
        target = min(64., max(.25, zoom * 1.2**steps))
        self.scale(target / zoom, target / zoom)
        center = self.mapToScene(self.viewport().rect().center())
        self.centerOn(center + anchor - self.mapToScene(point))
        self.editor.zoom_label.setText(f"{target:.0%}")
        event.accept()

    def keyPressEvent(self, event):
        directions = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                      Qt.Key.Key_Up: (0, 1), Qt.Key.Key_Down: (0, -1)}
        if event.key() in directions and self.editor.selection and self.drag_origin is None:
            dx, dy = directions[event.key()]
            step = self.editor.step.value()
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                step *= 10
            self.editor.translate_selection(dx * step, dy * step)
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton and self.drag_origin is None:
            self.pan_origin = event.position().toPoint()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if self.pan_origin is not None:
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        point = event.position().toPoint()
        location = self.mapToScene(point)
        if self.editor.pending:
            self.editor.place(location.x(), -location.y(), event.modifiers())
            return
        self.setFocus()
        index = next((item.data(0) for item in self.items(point) if item.data(0) is not None), None)
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            if index is not None:
                self.editor.selection.symmetric_difference_update({index})
                self.editor.redraw()
            return
        if index is None:
            self.frame_origin = point
            self.band.setGeometry(QRect(point, point))
            self.band.show()
        if index not in self.editor.selection:
            self.editor.selected = index
        self.drag_origin = point if self.editor.selected is not None else None
        self.editor.redraw()

    def mouseMoveEvent(self, event):
        if self.pan_origin is not None:
            self.auto_fit = False
            point = event.position().toPoint()
            move = point - self.pan_origin
            self.pan_origin = point
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - move.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - move.y())
        elif self.frame_origin is not None:
            self.band.setGeometry(QRect(self.frame_origin, event.position().toPoint()).normalized())
        elif self.drag_origin is not None:
            self.editor.preview_move(self.mapToScene(event.position().toPoint()) - self.mapToScene(self.drag_origin), event.modifiers())
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self.pan_origin = None
            self.viewport().unsetCursor()
        elif event.button() == Qt.MouseButton.LeftButton and self.frame_origin is not None:
            rect = QRect(self.frame_origin, event.position().toPoint()).normalized()
            self.band.hide()
            self.frame_origin = None
            self.editor.selection = {item.data(0) for item in self.items(rect, Qt.ItemSelectionMode.ContainsItemShape)
                                     if item.data(0) is not None}
            self.editor.redraw()
        elif event.button() == Qt.MouseButton.LeftButton and self.drag_origin is not None:
            delta = self.mapToScene(event.position().toPoint()) - self.mapToScene(self.drag_origin)
            self.drag_origin = None
            self.editor.finish_move(delta, event.modifiers())
        else:
            super().mouseReleaseEvent(event)


class ManualLayerDialog(QDialog):
    def __init__(self, layer, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ручная укладка — вид сверху")
        self.setStyleSheet("""
            QWidget { font-size: 13px; }
            QPushButton:disabled { background: #f0f2f5; color: #788493; border-color: #dce2e8; }
            QPushButton#applyLayout:enabled { background: #2367b1; color: white; }
            QLabel#layoutStatus { font-weight: 600; }
        """)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        available = (parent or self).screen().availableGeometry()
        height = 650 if isinstance(layer, ManualLayer) else 730
        self.resize(min(960, available.width() - 24), min(height, available.height() - 48))
        self.layer = layer
        self.report = Report()
        self.report_z = 0
        self.invalid = set()
        self.pending_history = None
        self.undo_stack = deque(maxlen=100)
        self.redo_stack = deque(maxlen=100)
        self.selected = None
        self.pending = None
        # Keep the validation result and actions visible even on short screens.
        outer = QVBoxLayout(self)
        self.editor_scroll = QScrollArea()
        self.editor_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.editor_scroll.setWidgetResizable(True)
        # Leave room for validation and both actions in a 360 px high window.
        self.editor_scroll.setMinimumSize(500, 200)
        body = QWidget()
        layout = self.editor_layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        self.editor_scroll.setWidget(body)
        outer.addWidget(self.editor_scroll, 1)
        buttons = ToolRow()
        layout.addLayout(buttons)
        add_button = QPushButton("Добавить")
        self.undo_button = QPushButton("↶")
        self.undo_button.setToolTip("Отменить действие (Ctrl+Z)")
        self.redo_button = QPushButton("↷")
        self.redo_button.setToolTip("Повторить действие (Ctrl+Y)")
        self.flip_button = QPushButton("Перевернуть")
        self.flip_button.setToolTip("Перевернуть пачку вокруг её локальной оси X (F)")
        self.rotate_button = QPushButton("↺ 90°")
        self.reverse_button = QPushButton("↻ 90°")
        self.rotate_button.setToolTip("Повернуть против часовой стрелки (R)")
        self.reverse_button.setToolTip("Повернуть по часовой стрелке (Shift+R)")
        self.duplicate_button = QPushButton("Дублировать")
        self.remove_button = QPushButton("Удалить")
        for group, button, action in (
            (buttons.first, self.undo_button, lambda: self.history(self.undo_stack, self.redo_stack)),
            (buttons.first, self.redo_button, lambda: self.history(self.redo_stack, self.undo_stack)),
            (buttons.first, add_button, lambda: self.start_placement(False)),
            (buttons.first, self.rotate_button, lambda: self.rotate()),
            (buttons.first, self.reverse_button, lambda: self.rotate(-1)),
            (buttons.second, self.flip_button, self.flip),
            (buttons.second, self.duplicate_button, self.duplicate),
            (buttons.second, self.remove_button, self.remove),
        ):
            button.clicked.connect(action)
            group.addWidget(button)
        self.view = LayerView(self)
        self.zoom_label = QLabel("100%")
        self.zoom_label.setFixedWidth(self.zoom_label.fontMetrics().horizontalAdvance("6400%") + 6)
        buttons.second.addWidget(self.zoom_label)
        fit = QPushButton("Вся схема")
        fit.setToolTip("Показать всю схему (Home)")
        fit.clicked.connect(self.show_full_view)
        buttons.second.addWidget(fit)
        QShortcut(Qt.Key.Key_Home, self, activated=self.show_full_view)
        for keys, button in (
            (("R", "К"), self.rotate_button), (("Shift+R", "Shift+К"), self.reverse_button),
            (("F", "А"), self.flip_button), (("Delete",), self.remove_button),
            (("Ctrl+D", "Ctrl+В"), self.duplicate_button),
            (("Ctrl+Z", "Ctrl+Я"), self.undo_button), (("Ctrl+Y", "Ctrl+Н"), self.redo_button),
        ):
            for key in keys:
                QShortcut(key, self, activated=button.click)
        layout.addWidget(self.view, 1)
        coordinates = ToolRow()
        layout.addLayout(coordinates)
        self.relative = QCheckBox("Смещение")
        self.relative.toggled.connect(self.show_coordinates)
        coordinates.first.addWidget(self.relative)
        self.x_field, self.y_field, self.step = NoWheelDoubleSpinBox(), NoWheelDoubleSpinBox(), NoWheelDoubleSpinBox()
        for label, field in (("X", self.x_field), ("Y", self.y_field), ("Шаг", self.step)):
            field.setDecimals(4)
            field.setRange(.0001 if field is self.step else -1e7, 1e7)
            field.setSuffix(" мм")
            # A platform spin box hint can include space for extra digits and separators.
            field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            group = coordinates.second if field is self.step else coordinates.first
            group.addWidget(QLabel(label))
            group.addWidget(field, 1)
            field.ensurePolished()
            widest = field.textFromValue(-field.maximum()) + field.suffix()
            field.setMinimumWidth(field.fontMetrics().horizontalAdvance(widest) + 48)
        self.step.setValue(1)
        self.step.setToolTip("Стрелки — один шаг, Ctrl + стрелки — десять шагов")
        self.move_button = QPushButton("Переместить")
        self.move_button.clicked.connect(self.move_to_fields)
        self.relative.setToolTip("Смещение от текущего положения вместо абсолютных координат угла выделения")
        coordinates.second.addWidget(self.move_button)
        contact = ToolRow()
        layout.addLayout(contact)
        self.snapping = QCheckBox("Привязка")
        self.snapping.setChecked(True)
        self.snapping.setToolTip("Удерживайте Alt для свободного перемещения")
        contact.first.addWidget(self.snapping)
        contact.first.addWidget(QLabel("До касания"))
        self.contact_buttons = []
        for arrow, dx, dy in (("←", -1, 0), ("→", 1, 0), ("↑", 0, 1), ("↓", 0, -1)):
            button = QPushButton(arrow)
            button.clicked.connect(lambda checked=False, x=dx, y=dy: self.to_contact(x, y))
            self.contact_buttons.append(button)
            contact.first.addWidget(button)
        self.above = QCheckBox("Уровень выше")
        self.above.toggled.connect(self.redraw)
        contact.second.addWidget(self.above)
        self.locate = QPushButton("К ошибке")
        self.locate.clicked.connect(self.locate_error)
        contact.second.addWidget(self.locate)
        contact.second.addStretch()
        self.block_button = QPushButton("Повторить блок…")
        self.block_button.clicked.connect(self.repeat_dialog)
        contact.second.addWidget(self.block_button)
        for key in ("Ctrl+A", "Ctrl+Ф"):
            QShortcut(key, self, activated=self.select_all)
        self.details = InfoLabel()
        self.info = InfoLabel()
        self.status = InfoLabel(1)
        self.status.setObjectName("layoutStatus")
        layout.addWidget(self.info)
        layout.addWidget(self.details)
        layout.addWidget(self.status)
        self.warning = InfoLabel(padding=12)
        self.warning.setStyleSheet("color: #922b19; background: #fff0e6; padding: 6px; font-weight: 600;")
        self.validation_row = QStackedLayout()
        valid = InfoLabel(padding=12)
        valid.setStyleSheet("color: #176345; background: #e6f4eb; padding: 6px;")
        valid.setText("Проверка пройдена. Раскладку можно применить.")
        self.validation_row.addWidget(valid)
        self.validation_row.addWidget(self.warning)
        outer.addLayout(self.validation_row)
        self.actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                        QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = self.actions.button(QDialogButtonBox.StandardButton.Ok)
        self.apply_button.setObjectName("applyLayout")
        self.apply_button.setText("Применить")
        self.actions.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        self.actions.accepted.connect(self.accept)
        self.actions.rejected.connect(self.reject)
        outer.addWidget(self.actions)
        if isinstance(self.layer, ManualLayer):
            self.single_levels(layout)
        self.refresh_after_edit("Выберите пачку и перетащите её мышью.")

    def single_levels(self, layout):
        bar = ToolRow()
        layout.insertLayout(0, bar)
        self.split_button = QPushButton("Редактировать уровни отдельно")
        self.split_button.clicked.connect(self.split_levels)
        self.single_level = NoWheelComboBox()
        self.single_level.setSizeAdjustPolicy(NoWheelComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.single_level.setMinimumContentsLength(19)
        self.single_level.currentIndexChanged.connect(self.change_single_level)
        self.repeat_single = QPushButton("Повторять выбранный слой")
        self.repeat_single.setToolTip("Заменить все уровни копиями выбранного слоя от настила")
        self.repeat_single.clicked.connect(self.use_single_template)
        self.copy_above = QPushButton("Копировать выше")
        self.copy_above.setToolTip("Копировать выделение или весь слой на следующий уровень")
        self.copy_above.clicked.connect(self.copy_up)
        bar.first.addWidget(self.split_button)
        bar.first.addWidget(self.single_level)
        bar.second.addWidget(self.copy_above)
        bar.second.addWidget(self.repeat_single)

    def use_single_template(self):
        self.remember(all_levels=True)
        self.layer.groups = [list(self.layer.placements)]
        self.layer.z = 0
        self.layer.independent = False
        self.pending = None
        self.refresh_after_edit("Выбранный слой повторяется по всей высоте. Отмена окна вернёт исходную схему.")

    def split_levels(self):
        self.remember(all_levels=True)
        layer = self.layer
        layer.groups = [list(layer.placements) for _ in range(max(1, layer.layers))]
        layer.independent = True
        self.refresh_after_edit("Уровни редактируются независимо.")

    def change_single_level(self, index):
        if index < 0:
            return
        self.layer.z = index
        self.pending = self.selected = None
        self.refresh_after_edit("Серым показан предыдущий уровень.")
        if self.single_level.hasFocus():
            self._reveal_control(self.single_level)

    def copy_up(self):
        layer = self.layer
        source = [layer.placements[i] for i in sorted(self.selection)] if self.selection else list(layer.placements)
        layer.z += 1
        self.selected = self.pending = None
        self.remember()
        start = len(layer.placements)
        layer.placements.extend(source)
        self.selection = set(range(start, len(layer.placements)))
        self.refresh_after_edit("Пачки скопированы на следующий уровень.")

    @property
    def selected(self):
        return min(self.selection, default=None)

    @selected.setter
    def selected(self, index):
        self.selection = set() if index is None else {index}

    def selection_bounds(self):
        shapes = [self.snap_bounds[i] for i in self.selection]
        return tuple(op(axis) for op, axis in zip((min, min, max, max), zip(*shapes)))

    def show_coordinates(self):
        for field in (self.move_button, self.x_field, self.y_field):
            field.setEnabled(bool(self.selection))
        x = y = 0
        if self.selection and not self.relative.isChecked():
            x, y, _, _ = self.selection_bounds()
        self.x_field.setValue(x)
        self.y_field.setValue(y)
        self.displayed_xy = self.x_field.value(), self.y_field.value()

    def move_to_fields(self):
        x, y = self.x_field.value(), self.y_field.value()
        if not self.relative.isChecked():
            left, bottom, _, _ = self.selection_bounds()
            x = x - left if x != self.displayed_xy[0] else 0
            y = y - bottom if y != self.displayed_xy[1] else 0
        self.translate_selection(x, y)
        self.view.setFocus()

    def translate_selection(self, dx, dy):
        if not dx and not dy:
            return
        self.remember()
        self.pending = None
        for index in self.selection:
            p = self.layer.placements[index]
            self.layer.placements[index] = replace(p, x_mm=p.x_mm + dx, y_mm=p.y_mm + dy)
        self.refresh_after_edit("Положение изменено.")

    def focusNextPrevChild(self, next_child):
        moved = super().focusNextPrevChild(next_child)
        if moved:
            # Wait for the scroll area to finish its own focus handling.
            QTimer.singleShot(0, self, self.reveal_focused_control)
        return moved

    def reveal_focused_control(self):
        self._reveal_control(self.focusWidget())

    def _reveal_control(self, widget):
        scroll = self.editor_scroll
        if widget and scroll.widget().isAncestorOf(widget):
            viewport = scroll.viewport()
            origin = widget.mapTo(viewport, QPoint())
            for bar, start, size, available in (
                (scroll.horizontalScrollBar(), origin.x(), widget.width(), viewport.width()),
                (scroll.verticalScrollBar(), origin.y(), widget.height(), viewport.height()),
            ):
                # Keep the leading edge visible even for controls wider than the viewport.
                if start < 0 or size >= available:
                    bar.setValue(bar.value() + start)
                elif start + size > available:
                    bar.setValue(bar.value() + start + size - available)

    def show_full_view(self):
        self.view.fit_content()
        self._reveal_control(self.view)

    def locate_error(self):
        keys = sorted(self.report.invalid)
        if not keys:
            return
        current = (self.report_z, self.selected)
        z, index = keys[(keys.index(current)+1) % len(keys)] if current in keys else keys[0]
        if z != self.report_z:
            if isinstance(self.layer, ManualLayer):
                self.single_level.setCurrentIndex(round((z-self.layer.base_height_mm)/self.layer.bundle_height_mm))
            else:
                self.level.setCurrentIndex(self.level.findData(z))
        self.selected = index
        self.redraw()
        self.view.auto_fit = False
        self.view.centerOn(self.items_by_index[index])
        self._reveal_control(self.view)

    def upper_shapes(self):
        if self.layer.z+1 < len(self.layer.groups):
            for p in self.layer.groups[self.layer.z+1]:
                yield self.layer.profile(p)

    def describe_selection(self):
        if len(self.selection) != 1:
            return ""
        i = self.selected
        p = self.layer.placements[i]
        key = self.report_z, i
        shape = self.layer.profile(p)
        percent = self.report.contacts.get(key)
        label = "Опора"
        if percent is None:
            label = "Настил"
            percent = 100*contact_fraction(shape, self.layer.pallet)
        angle = p.rotated*90 + p.half_turned*180
        flip = " · перевёрнута" if p.flipped else ""
        text = f"Пачка № {i+1} · {angle}°{flip} · {label} {percent:.2f}% ({shape.area*percent/100:.2f} мм²)"
        for kind, region in self.report.regions.get(key, ()):
            label = {"support": "Без опоры", "collision": "Пересечение", "outside": "За рабочей областью"}[kind]
            text += f" · {label} {region.area:.3f} мм²"
        return text

    def rebuild_background(self):
        self.items_by_index = {}
        self.drawn_placements = ()
        self.drawn_regions = {}
        self.drawn_styles = {}
        self.guides = []
        self.snap_bounds = []
        self.zones = []
        scene = self.view.scene()
        scene.clear()
        deck_pen = QPen(QColor("#a27d50"))
        deck_pen.setCosmetic(True)
        scene.addPath(outline_path(self.layer.pallet), deck_pen, QBrush(QColor("#eedec9")))
        pen = QPen(QColor("#74839a"))
        pen.setCosmetic(True)
        pen.setStyle(Qt.PenStyle.DashLine)
        if self.layer.envelope.bounds != self.layer.pallet.bounds:
            scene.addPath(outline_path(self.layer.envelope), pen)
        self.draw_context(scene)
        if self.above.isChecked():
            pen = QPen(QColor("#796097"), 1, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            for shape in self.upper_shapes():
                scene.addPath(outline_path(shape), pen).setZValue(3)
        for _ in range(2):
            guide = scene.addLine(0, 0, 0, 0, QPen(QColor("#078263"), 0, Qt.PenStyle.DashLine))
            guide.setZValue(4)
            guide.hide()
            self.guides.append(guide)

    def bundle_brush(self, placement, selected, rect):
        color = QColor(self.fill_color(placement, selected))
        if isinstance(self.layer, ManualLayer):
            rectangular = self.layer.rectangular
        else:
            rectangular = self.layer.project.order[placement.item].bundle.mode == "rectangular"
        if not rectangular or not straps_visible():
            return QBrush(color)
        # A brush leaves hit testing, drag outlines and error hatching intact.
        axis, start, end = strap_span(rect.width(), rect.height())
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft() if axis else rect.topRight())
        span = rect.height() if axis else rect.width()
        gradient.setColorAt(start/span - .0001, color)
        gradient.setColorAt(start/span, QColor(STRAP_COLOR))
        gradient.setColorAt(end/span, QColor(STRAP_COLOR))
        gradient.setColorAt(end/span + .0001, color)
        return QBrush(gradient)

    def redraw(self):
        background = (self.layer.z, self.layer.envelope.bounds, self.above.isChecked(), getattr(self.layer, "independent", None))
        rebuild = getattr(self, "background_key", None) != background
        if rebuild:
            self.rebuild_background()
            self.background_key = background
        scene = self.view.scene()
        for guide in self.guides:
            guide.hide()
        placements = tuple(self.layer.placements)
        changed = rebuild or placements != self.drawn_placements
        if changed:
            old_bounds, old_zones = self.snap_bounds, self.zones
            self.snap_bounds = []
            self.zones = []
            for i in range(len(placements), len(self.drawn_placements)):
                scene.removeItem(self.items_by_index.pop(i))
                self.drawn_styles.pop(i, None)
                self.drawn_regions.pop(i, None)
        for index, placement in enumerate(placements):
            item = self.items_by_index.get(index)
            if item is None or self.drawn_placements[index] != placement:
                shape = self.layer.profile(placement)
                if item is None:
                    item = scene.addPath(outline_path(shape))
                    self.items_by_index[index] = item
                    item.setData(0, index)
                else:
                    item.setPath(outline_path(shape))
                self.drawn_styles.pop(index, None)
                self.snap_bounds.append(shape.bounds)
                self.zones.append(self.zone(placement, shape))
            elif changed:
                self.snap_bounds.append(old_bounds[index])
                self.zones.append(old_zones[index])
            if not item.pos().isNull():
                item.setPos(0, 0)
            selected = index in self.selection
            style = (selected, index in self.invalid, getattr(placement, "item", None))
            if self.drawn_styles.get(index) != style:
                pen = QPen(QColor("#005cb5"), 2) if selected else QPen(QColor("#36516d"))
                if index in self.invalid:
                    pen = QPen(QColor("#bc1929"), 3)
                pen.setCosmetic(True)
                item.setPen(pen)
                item.setBrush(self.bundle_brush(placement, selected, item.path().boundingRect()))
                item.setZValue(2 if selected else 1)
                self.drawn_styles[index] = style
            regions = self.report.regions.get((self.report_z, index), ())
            if self.drawn_regions.get(index, ()) == regions:
                continue
            self.drawn_regions[index] = regions
            for child in item.childItems():
                child.setParentItem(None)
                scene.removeItem(child)
            for kind, region in regions:
                for part in get_parts(region):
                    if part.geom_type != "Polygon" or part.is_empty:
                        continue
                    color = "#ee8700" if kind == "support" else "#d81727"
                    hatch = scene.addPath(outline_path(part), QPen(Qt.PenStyle.NoPen),
                                          QBrush(QColor(color), Qt.BrushStyle.BDiagPattern))
                    hatch.setParentItem(item)
                    hatch.setData(0, index)
        if changed:
            self.drawn_placements = placements
            self.spatial_index = STRtree(self.zones)
            self.snap_bounds.extend((self.layer.pallet.bounds, self.layer.envelope.bounds))
            self.snap_bounds.extend(self.context_bounds())
            self.update_content_bounds()
        self.locate.setEnabled(bool(self.report.invalid))
        for button in self.contact_buttons:
            button.setEnabled(bool(self.selection))
        self.show_coordinates()
        self.undo_button.setEnabled(bool(self.undo_stack))
        self.redo_button.setEnabled(bool(self.redo_stack))
        self.flip_button.setEnabled(len(self.selection) == 1 and
                                    (self.layer.placements[self.selected].flipped or
                                     self.layer.can_flip(self.layer.placements[self.selected])))
        for button in (self.reverse_button, self.rotate_button, self.duplicate_button, self.remove_button, self.block_button):
            button.setEnabled(bool(self.selection))
        self.info.setText(f"Пачек на слое: {len(self.layer.placements)}  ·  Слоёв: {self.layer.layers}  ·  Выбрано: {len(self.selection)}")
        if self.layer.placements:
            bounds = self.snap_bounds[:len(self.layer.placements)]
            x0, y0, x1, y1 = [op(values) for op, values in zip((min, min, max, max), zip(*bounds))]
            _, _, length, width = self.layer.pallet.bounds
            edges = " / ".join(f"{max(0, v):.2f}" for v in (-x0, x1-length, -y0, y1-width))
            self.info.setText(self.info.text() + f" · Слой {x1-x0:.2f} × {y1-y0:.2f} мм"
                              f" · Свес слева / справа / спереди / сзади {edges} мм")
        self.details.setText(self.describe_selection())
        if not self.details.text():
            self.details.setText("Выберите пачку для просмотра её параметров.")
        if self.selection and len(self.selection) != len(self.layer.placements):
            x, y, right, top = self.selection_bounds()
            self.info.setText(self.info.text() + f"  ·  Выделение {right-x:.3f} × {top-y:.3f} мм")

    def zone(self, piece, shape):
        return collision_zone(shape, self.layer.bundle.mode == "dxf_bounds")

    def obstacles(self, piece, excluded, region=None):
        indices = range(len(self.zones)) if region is None else self.spatial_index.query(region)
        return [self.zones[i] for i in indices if i not in excluded]

    def to_contact(self, dx, dy):
        try:
            distance = min(first_contact(self.zones[i], self.obstacles(self.layer.placements[i], self.selection),
                                         self.layer.envelope, dx, dy) for i in self.selection)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        if distance > 1e-8:
            self.translate_selection(dx * distance, dy * distance)
        else:
            self.status.setText("Дальнейшее перемещение невозможно.")

    def draw_context(self, scene):
        if self.layer.z:
            for piece in self.layer.groups[self.layer.z-1]:
                scene.addPath(outline_path(self.layer.profile(piece)), QPen(QColor("#858d95")),
                              QBrush(QColor("#cdd2d7")))

    def fill_color(self, placement, selected):
        return "#82b9ea" if selected else "#d2e3f2"

    def start_placement(self, rotated):
        self.pending = ManualPlacement(0, 0, rotated)
        self.status.setText("Щёлкните в точке нижнего левого угла габаритов новой пачки.")

    def select_all(self):
        self.selection = set(range(len(self.layer.placements)))
        self.redraw()

    def repeat_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Повторить блок")
        layout = QFormLayout(dialog)
        x, y, right, top = self.selection_bounds()
        nx, ny = NoWheelSpinBox(), NoWheelSpinBox()
        for field in (nx, ny):
            field.setRange(1, 10000)
        nx.setValue(2)
        dx, dy = NoWheelDoubleSpinBox(), NoWheelDoubleSpinBox()
        for field, value in ((dx, right-x), (dy, top-y)):
            field.setDecimals(4)
            field.setRange(-1e7, 1e7)
            field.setValue(value)
            field.setSuffix(" мм")
        layout.addRow(QLabel("Количество включает исходный блок."))
        for name, field in (("Столбцы", nx), ("Ряды", ny), ("Шаг X", dx), ("Шаг Y", dy)):
            layout.addRow(name, field)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Повторить")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        layout.addRow(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        if dialog.exec():
            if (nx.value() > 1 and not dx.value()) or (ny.value() > 1 and not dy.value()):
                self.status.setText("Задайте ненулевой шаг повторения.")
                return
            if nx.value() * ny.value() * len(self.selection) > 10000:
                self.status.setText("Слишком много пачек для одной операции. Уменьшите число повторов.")
                return
            self.copy_block([(i*dx.value(), j*dy.value()) for j in range(ny.value())
                             for i in range(nx.value()) if i or j])

    def copy_block(self, offsets):
        if not offsets:
            return
        self.remember()
        self.pending = None
        pieces = self.layer.placements
        start = len(pieces)
        originals = [pieces[i] for i in sorted(self.selection)]
        pieces.extend(replace(p, x_mm=p.x_mm+dx, y_mm=p.y_mm+dy)
                      for dx, dy in offsets for p in originals)
        self.selection = set(range(start, len(pieces)))
        self.refresh_after_edit("Блок скопирован.")

    def duplicate(self):
        if len(self.selection) > 1:
            self.pending = tuple(sorted(self.selection))
            self.status.setText("Укажите нижний левый угол копии блока.")
            return
        self.pending = self.layer.placements[self.selected]
        self.status.setText("Укажите положение копии.")

    def place(self, x, y, modifiers=Qt.KeyboardModifier.NoModifier):
        if isinstance(self.pending, tuple):
            self.selection = set(self.pending)
            left, bottom, _, _ = self.selection_bounds()
            self.copy_block([(x-left, y-bottom)])
            return
        placement = self.snap(replace(self.pending, x_mm=x, y_mm=y), modifiers=modifiers)
        self.pending = None
        self.apply_placement(placement, None)

    def preview_move(self, delta, modifiers=Qt.KeyboardModifier.NoModifier):
        current = self.layer.placements[self.selected]
        moved = self.moved_placement(delta, modifiers)
        for i in self.selection:
            self.items_by_index[i].setPos(moved.x_mm-current.x_mm, current.y_mm-moved.y_mm)
        left, bottom, right, top = self.layer.envelope.bounds
        gx, gy = self.guides
        gx.setLine(moved.x_mm, -bottom, moved.x_mm, -top)
        gy.setLine(left, -moved.y_mm, right, -moved.y_mm)
        gx.setVisible(abs(moved.x_mm-current.x_mm-delta.x()) > 1e-8)
        gy.setVisible(abs(moved.y_mm-current.y_mm+delta.y()) > 1e-8)

    def moved_placement(self, delta, modifiers=Qt.KeyboardModifier.NoModifier):
        current = self.layer.placements[self.selected]
        placement = replace(current, x_mm=current.x_mm + delta.x(),
                            y_mm=current.y_mm - delta.y())
        return self.snap(placement, self.selected, modifiers)

    def context_bounds(self):
        return ()

    def snap(self, placement, skip=None, modifiers=Qt.KeyboardModifier.NoModifier):
        if not self.snapping.isChecked() or modifiers & Qt.KeyboardModifier.AltModifier:
            return placement
        x0, y0 = placement.x_mm, placement.y_mm
        left, bottom, right, top = (self.snap_bounds[skip] if skip is not None
                                    else self.layer.profile(placement).bounds)
        width, height = right - left, top - bottom
        bounds = self.snap_bounds.copy()
        if skip is not None:
            for i in sorted(self.selection, reverse=True):
                del bounds[i]
        xs = [x for left, _, right, _ in bounds for x in (left, right, left - width, right - width)]
        ys = [y for _, bottom, _, top in bounds for y in (bottom, top, bottom - height, top - height)]
        tolerance = 5 / self.view.transform().m11()

        def nearest(value, guides):
            candidate = min(guides, key=lambda guide: abs(guide - value))
            return candidate if abs(candidate - value) <= tolerance else value

        x, y = nearest(x0, xs), nearest(y0, ys)
        if skip is not None and len(self.selection) > 1:
            # A guide for the dragged piece may push another piece past the limit.
            anchor = self.layer.placements[skip]
            xmin, ymin, xmax, ymax = self.selection_bounds()
            west, south, east, north = self.layer.envelope.bounds
            if not west - xmin <= x - anchor.x_mm <= east - xmax:
                x = x0
            if not south - ymin <= y - anchor.y_mm <= north - ymax:
                y = y0
            return replace(placement, x_mm=x, y_mm=y)
        padding = tolerance * 2
        region = box(x0-padding, y0-padding, x0+width+padding, y0+height+padding)
        obstacles = self.obstacles(placement, set() if skip is None else self.selection, region)
        if not obstacles:
            return replace(placement, x_mm=x, y_mm=y)
        zone = self.zone(placement, self.layer.profile(placement))
        close = [o for o in obstacles if zone.distance(o) <= tolerance * 2]
        if not close:
            return replace(placement, x_mm=x, y_mm=y)
        candidates = [(x-x0, y-y0)]
        for o in close:
            line = shortest_line(zone, o)
            if 1e-8 < line.length <= tolerance:
                (a, b), (c, d) = line.coords
                candidates.insert(0, (c-a, d-b))
        for dx, dy in sorted(candidates, key=lambda v: v[0]**2+v[1]**2 if any(v) else float("inf")):
            moved = affinity.translate(zone, dx, dy)
            if (self.layer.envelope.covers(moved)
                    and all(moved.intersection(o).area <= 1e-8 for o in close)):
                return replace(placement, x_mm=x0+dx, y_mm=y0+dy)
        return placement


    def finish_move(self, delta, modifiers=Qt.KeyboardModifier.NoModifier):
        for guide in self.guides:
            guide.hide()
        for i in self.selection:
            self.items_by_index[i].setPos(0, 0)
        if delta.isNull():
            return
        moved = self.moved_placement(delta, modifiers)
        current = self.layer.placements[self.selected]
        self.translate_selection(moved.x_mm-current.x_mm, moved.y_mm-current.y_mm)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.view.frame_origin is not None:
            self.view.band.hide()
            self.view.frame_origin = None
            return
        if event.key() == Qt.Key.Key_Escape and (self.pending or self.view.drag_origin is not None):
            self.pending = self.view.drag_origin = None
            self.refresh_after_edit("Операция отменена.")
            return
        super().keyPressEvent(event)

    def snapshot(self, all_levels=False):
        if all_levels:
            groups = tuple(tuple(level) for level in self.layer.groups)
            return groups, self.layer.independent
        return tuple(self.layer.placements), None

    def remember(self, all_levels=False):
        self.pending_history = self.snapshot(all_levels), (self.layer.z, self.selection.copy())
        self.redo_stack.clear()
        self.view.drag_origin = None

    def history(self, source, target):
        if not source:
            return
        self.pending = self.view.drag_origin = None
        (placements, independent), before, after = source.pop()
        level, selected = before
        # A local snapshot must read the edited level even after navigation.
        if independent is None:
            self.layer.z = level
        target.append((self.snapshot(all_levels=independent is not None), after, before))
        if independent is not None:
            self.layer.z = level
            self.layer.independent = independent
            self.layer.groups = [list(group) for group in placements]
        else:
            self.layer.placements[:] = placements
        self.selection = selected
        self.refresh_after_edit("Действие отменено." if source is self.undo_stack else "Действие повторено.")

    def rotate(self, direction=1):
        self.pending = None
        self.remember()
        left, bottom, right, top = self.selection_bounds()
        cx, cy = (left+right)/2, (bottom+top)/2
        for i in self.selection:
            current = self.layer.placements[i]
            x0, y0, x1, y1 = self.snap_bounds[i]
            x = cx - direction*((y0+y1)/2-cy) - (y1-y0)/2
            y = cy + direction*((x0+x1)/2-cx) - (x1-x0)/2
            turns = (current.rotated + 2 * current.half_turned + direction) % 4
            self.layer.placements[i] = replace(current, x_mm=x, y_mm=y,
                                                rotated=bool(turns % 2), half_turned=turns >= 2)
        self.refresh_after_edit("Выделение повёрнуто.")

    def flip(self):
        self.pending = None
        current = self.layer.placements[self.selected]
        if current.flipped or self.layer.can_flip(current):
            self.apply_placement(replace(current, flipped=not current.flipped), self.selected)

    def remove(self):
        self.remember()
        self.pending = None
        for i in sorted(self.selection, reverse=True):
            self.layer.placements.pop(i)
        self.selected = None
        self.refresh_after_edit("Пачка удалена.")

    def apply_placement(self, placement, index):
        self.remember()
        if index is None:
            self.selected = len(self.layer.placements)
            self.layer.placements.append(placement)
        else:
            self.layer.placements[index] = placement
        self.refresh_after_edit("Положение изменено.")

    def update_content_bounds(self):
        bounds = self.snap_bounds[:len(self.layer.placements)] + [self.layer.envelope.bounds]
        x0 = min(b[0] for b in bounds)
        y0 = min(b[1] for b in bounds)
        x1 = max(b[2] for b in bounds)
        y1 = max(b[3] for b in bounds)
        padding = max(x1 - x0, y1 - y0) * 0.06
        rect = QRectF(x0 - padding, -y1 - padding, x1 - x0 + 2 * padding, y1 - y0 + 2 * padding)
        # Home always fits the latest content. Only grow the scrollable range:
        # shrinking it during an edit would clamp a manually panned view.
        initial = self.view.content.isEmpty()
        self.view.content = rect
        # Leave room to centre even a distant error at the minimum zoom.
        span = max(rect.width(), rect.height())
        if initial or not self.view.sceneRect().contains(rect.adjusted(-span, -span, span, span)):
            margin = span * 32
            extent = rect.adjusted(-margin, -margin, margin, margin)
            self.view.setSceneRect(extent if initial else self.view.sceneRect().united(extent))
        if initial:
            self.view.fit_content()

    def refresh_after_edit(self, message):
        if self.pending_history is not None:
            # Capture the result before the next selection or level change.
            snapshot, before = self.pending_history
            self.undo_stack.append((snapshot, before, (self.layer.z, self.selection.copy())))
            self.pending_history = None
        self.edit_message = message
        self.update_validation()

    def update_warning(self, threshold, extra=()):
        reasons = []
        # The active level can be valid while a different one lost its support.
        unsupported = [key for key, regions in self.report.regions.items()
                       if any(kind == "support" for kind, _ in regions)]
        if unsupported:
            z, i = min(unsupported, key=self.report.contacts.get)
            percent = self.report.contacts[z, i]
            if isinstance(self.layer, ManualLayer):
                number = 1 + round((z-self.layer.base_height_mm)/self.layer.bundle_height_mm)
            else:
                number = self.layer.levels().index(z) + 1
            support = "нет опоры (0%)" if percent == 0 else f"опора {percent:.2f}%"
            reasons.append(f"Слой {number} ({z:g} мм), пачка № {i+1} — {support}, требуется ≥ {threshold:g}%.")
        for reason, keys in self.report.errors.items():
            if reason == "Недостаточная опора":
                continue
            if keys:
                z, i = keys[0]
                reason += f" ({z:g} мм, пачка № {i+1})"
            reasons.append(reason)
        reasons.extend(extra)
        message = "Применение заблокировано. " + " · ".join(reasons) if reasons else ""
        self.warning.setText(message)
        self.validation_row.setCurrentIndex(1 if message else 0)
        self.apply_button.setToolTip(message)

    def update_validation(self):
        report = self.layer.validate()
        layer = self.layer
        z = round(layer.base_height_mm + layer.z*layer.bundle_height_mm, 9)
        self.report, self.report_z = report, z
        self.invalid = {i for level, i in report.invalid if level == z}
        self.split_button.setEnabled(not layer.independent)
        self.single_level.setEnabled(layer.independent)
        self.repeat_single.setEnabled(layer.independent and bool(layer.placements))
        if not layer.independent:
            self.copy_above.setEnabled(False)
            with QSignalBlocker(self.single_level):
                self.single_level.clear()
                self.single_level.addItem("Единый шаблон")
        else:
            if len(layer.groups) < layer.fitting_layers and layer.groups[-1]:
                layer.groups.append([])
            with QSignalBlocker(self.single_level):
                self.single_level.clear()
                for i, group in enumerate(layer.groups):
                    height = layer.base_height_mm + i*layer.bundle_height_mm
                    self.single_level.addItem(f"Уровень {i+1} · {height:g} мм · {len(group)} пач.")
                self.single_level.setCurrentIndex(layer.z)
            self.copy_above.setEnabled(bool(layer.placements) and layer.z+1 < len(layer.groups))
        self.apply_button.setEnabled(not report.errors)
        self.update_warning(layer.optimization.minimum_support_percent if layer.optimization else 95)
        text = self.edit_message
        if report.minimum and not report.errors:
            text += f"  Минимальная межслойная опора {report.minimum[0]:.2f}%."
        self.status.setText(text)
        self.redraw()

    def accept(self):
        self.update_validation()
        if self.apply_button.isEnabled():
            super().accept()
