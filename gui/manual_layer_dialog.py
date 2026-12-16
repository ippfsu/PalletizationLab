"""Top-down editing of one DXF layer."""

from collections import deque
from dataclasses import replace

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QShortcut, QBrush, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QDialog, QDialogButtonBox, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel,
    QPushButton, QVBoxLayout,
)

from models.manual_layer import ManualPlacement


def outline_path(shape):
    path = QPainterPath()
    for ring in (shape.exterior, *shape.interiors):
        first, *points = ring.coords
        path.moveTo(first[0], -first[1])
        for x, y in points:
            path.lineTo(x, -y)
        path.closeSubpath()
    return path


class LayerView(QGraphicsView):
    def __init__(self, editor):
        super().__init__(QGraphicsScene(editor), editor)
        self.editor = editor
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.drag_origin = None
        self.pan_origin = None
        self.content = QRectF()
        self.auto_fit = True
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setToolTip("Колесо — масштаб, зажатое колесо — панорама, Home — вся схема")
        self.setMinimumSize(550, 380)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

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
            self.editor.place(location.x(), -location.y())
            return
        self.setFocus()
        item = self.itemAt(point)
        index = item.data(0) if item else None
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            if index is not None:
                self.editor.selection.symmetric_difference_update({index})
                self.editor.redraw()
            return
        if index not in self.editor.selection:
            self.editor.selected = index
        self.drag_origin = location if self.editor.selected is not None else None
        self.editor.redraw()

    def mouseMoveEvent(self, event):
        if self.pan_origin is not None:
            self.auto_fit = False
            point = event.position().toPoint()
            move = point - self.pan_origin
            self.pan_origin = point
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - move.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - move.y())
        elif self.drag_origin is not None:
            self.editor.preview_move(self.mapToScene(event.position().toPoint()) - self.drag_origin)
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self.pan_origin = None
            self.viewport().unsetCursor()
        elif event.button() == Qt.MouseButton.LeftButton and self.drag_origin is not None:
            delta = self.mapToScene(event.position().toPoint()) - self.drag_origin
            self.drag_origin = None
            self.editor.finish_move(delta)
        else:
            super().mouseReleaseEvent(event)


class ManualLayerDialog(QDialog):
    def __init__(self, layer, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ручная укладка DXF — вид сверху")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(820, 650)
        self.layer = layer
        self.invalid = set()
        self.undo_stack = deque(maxlen=100)
        self.redo_stack = deque(maxlen=100)
        self.selected = None
        self.pending = None
        layout = QVBoxLayout(self)
        buttons = QHBoxLayout()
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
        for button, action in (
            (self.undo_button, lambda: self.history(self.undo_stack, self.redo_stack)),
            (self.redo_button, lambda: self.history(self.redo_stack, self.undo_stack)),
            (add_button, lambda: self.start_placement(False)),
            (self.rotate_button, lambda: self.rotate()),
            (self.reverse_button, lambda: self.rotate(-1)),
            (self.flip_button, self.flip),
            (self.duplicate_button, self.duplicate),
            (self.remove_button, self.remove),
        ):
            button.clicked.connect(action)
            buttons.addWidget(button)
        self.view = LayerView(self)
        self.zoom_label = QLabel("100%")
        buttons.addWidget(self.zoom_label)
        fit = QPushButton("Вся схема")
        fit.setToolTip("Показать всю схему (Home)")
        fit.clicked.connect(self.view.fit_content)
        buttons.addWidget(fit)
        QShortcut(Qt.Key.Key_Home, self, activated=self.view.fit_content)
        for keys, button in (
            (("R", "К"), self.rotate_button), (("Shift+R", "Shift+К"), self.reverse_button),
            (("F", "А"), self.flip_button), (("Delete",), self.remove_button),
            (("Ctrl+D", "Ctrl+В"), self.duplicate_button),
            (("Ctrl+Z", "Ctrl+Я"), self.undo_button), (("Ctrl+Y", "Ctrl+Н"), self.redo_button),
        ):
            for key in keys:
                QShortcut(key, self, activated=button.click)
        layout.addWidget(self.view)
        coordinates = QHBoxLayout()
        layout.addLayout(coordinates)
        self.relative = QCheckBox("Смещение")
        self.relative.toggled.connect(self.show_coordinates)
        coordinates.addWidget(self.relative)
        self.x_field, self.y_field, self.step = QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox()
        for label, field in (("X", self.x_field), ("Y", self.y_field), ("Шаг", self.step)):
            field.setDecimals(4)
            field.setRange(.0001 if field is self.step else -1e7, 1e7)
            field.setSuffix(" мм")
            coordinates.addWidget(QLabel(label))
            coordinates.addWidget(field)
        self.step.setValue(1)
        self.step.setToolTip("Стрелки — один шаг, Ctrl + стрелки — десять шагов")
        self.move_button = QPushButton("Переместить")
        self.move_button.clicked.connect(self.move_to_fields)
        self.relative.setToolTip("Смещение от текущего положения вместо абсолютных координат угла выделения")
        coordinates.addWidget(self.move_button)
        self.info = QLabel()
        self.status = QLabel("Выберите пачку и перетащите её мышью.")
        self.status.setWordWrap(True)
        layout.addWidget(self.info)
        layout.addWidget(self.status)
        self.actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                        QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = self.actions.button(QDialogButtonBox.StandardButton.Ok)
        self.apply_button.setText("Применить")
        self.actions.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        self.actions.accepted.connect(self.accept)
        self.actions.rejected.connect(self.reject)
        layout.addWidget(self.actions)
        self.refresh_after_edit("Выберите пачку и перетащите её мышью.")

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
        self.refresh_after_edit("Положение сохранено.")

    def redraw(self):
        self.items_by_index = {}
        self.snap_bounds = []
        scene = self.view.scene()
        scene.clear()
        pen = QPen(QColor("#74839a"))
        pen.setCosmetic(True)
        pen.setStyle(Qt.PenStyle.DashLine)
        scene.addPath(outline_path(self.layer.envelope), pen)
        pen = QPen(QColor("#a27d50"))
        pen.setCosmetic(True)
        scene.addPath(outline_path(self.layer.pallet), pen, QBrush(QColor("#eedec9")))
        self.draw_context(scene)
        for index, placement in enumerate(self.layer.placements):
            selected = index in self.selection
            color = self.fill_color(placement, selected)
            pen = QPen(QColor("#36516d"))
            if index in self.invalid:
                pen = QPen(QColor("#bc1929"), 3)
            pen.setCosmetic(True)
            shape = self.layer.profile(placement)
            self.snap_bounds.append(shape.bounds)
            item = scene.addPath(outline_path(shape), pen, QBrush(QColor(color)))
            self.items_by_index[index] = item
            item.setData(0, index)
            item.setZValue(2 if selected else 1)
        self.snap_bounds.extend((self.layer.pallet.bounds, self.layer.envelope.bounds))
        self.snap_bounds.extend(self.context_bounds())
        self.show_coordinates()
        self.undo_button.setEnabled(bool(self.undo_stack))
        self.redo_button.setEnabled(bool(self.redo_stack))
        self.flip_button.setEnabled(len(self.selection) == 1 and
                                    self.layer.can_flip(self.layer.placements[self.selected]))
        for button in (self.reverse_button, self.rotate_button, self.duplicate_button, self.remove_button):
            button.setEnabled(bool(self.selection) if button is self.remove_button else len(self.selection) == 1)
        self.info.setText(f"Пачек на слое: {self.layer.bundles_per_layer}  ·  Слоёв: {self.layer.layers}  ·  Выбрано: {len(self.selection)}")
        if self.selection:
            x, y, right, top = self.selection_bounds()
            self.info.setText(self.info.text() + f"  ·  {right-x:.3f} × {top-y:.3f} мм")

    def draw_context(self, scene):
        pass

    def fill_color(self, placement, selected):
        return "#82b9ea" if selected else "#d2e3f2"

    def start_placement(self, rotated):
        self.pending = ManualPlacement(0, 0, rotated)
        self.status.setText("Щёлкните в точке нижнего левого угла габаритов новой пачки.")

    def duplicate(self):
        self.pending = self.layer.placements[self.selected]
        self.status.setText("Укажите положение копии.")

    def place(self, x, y):
        placement = self.snap(replace(self.pending, x_mm=x, y_mm=y))
        self.pending = None
        self.apply_placement(placement, None)

    def preview_move(self, delta):
        current = self.layer.placements[self.selected]
        moved = self.moved_placement(delta)
        for i in self.selection:
            self.items_by_index[i].setPos(moved.x_mm-current.x_mm, current.y_mm-moved.y_mm)

    def moved_placement(self, delta):
        current = self.layer.placements[self.selected]
        placement = replace(current, x_mm=current.x_mm + delta.x(),
                            y_mm=current.y_mm - delta.y())
        return self.snap(placement, self.selected)

    def context_bounds(self):
        return ()

    def snap(self, placement, skip=None):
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

        return replace(placement, x_mm=nearest(x0, xs), y_mm=nearest(y0, ys))


    def finish_move(self, delta):
        if delta.isNull():
            for i in self.selection:
                self.items_by_index[i].setPos(0, 0)
            return
        moved = self.moved_placement(delta)
        current = self.layer.placements[self.selected]
        self.translate_selection(moved.x_mm-current.x_mm, moved.y_mm-current.y_mm)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and (self.pending or self.view.drag_origin is not None):
            self.pending = self.view.drag_origin = None
            self.refresh_after_edit("Операция отменена.")
            return
        super().keyPressEvent(event)

    def snapshot(self):
        return getattr(self.layer, "z", None), tuple(self.layer.placements), self.selection.copy()

    def remember(self):
        self.undo_stack.append(self.snapshot())
        self.redo_stack.clear()
        self.view.drag_origin = None

    def history(self, source, target):
        if not source:
            return
        self.pending = self.view.drag_origin = None
        level, placements, selected = source.pop()
        if level is not None and level != self.layer.z:
            self.layer.z = level
            self.selected = None
        target.append(self.snapshot())
        self.layer.placements[:] = placements
        self.selection = selected
        self.refresh_after_edit("Действие отменено." if source is self.undo_stack else "Действие повторено.")

    def rotate(self, direction=1):
        self.pending = None
        current = self.layer.placements[self.selected]
        x0, y0, x1, y1 = self.layer.profile(current).bounds
        shift = ((x1 - x0) - (y1 - y0)) / 2
        turns = (current.rotated + 2 * current.half_turned + direction) % 4
        turned = replace(current, x_mm=current.x_mm + shift, y_mm=current.y_mm - shift,
                         rotated=bool(turns % 2), half_turned=turns >= 2)
        self.apply_placement(turned, self.selected)

    def flip(self):
        self.pending = None
        current = self.layer.placements[self.selected]
        if self.layer.can_flip(current):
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
        self.refresh_after_edit("Положение сохранено.")

    def refresh_after_edit(self, message):
        bounds = [self.layer.envelope.bounds]
        bounds.extend(self.layer.profile(p).bounds for p in self.layer.placements)
        x0 = min(b[0] for b in bounds)
        y0 = min(b[1] for b in bounds)
        x1 = max(b[2] for b in bounds)
        y1 = max(b[3] for b in bounds)
        padding = max(x1 - x0, y1 - y0) * 0.06
        rect = QRectF(x0 - padding, -y1 - padding, x1 - x0 + 2 * padding, y1 - y0 + 2 * padding)
        if rect != self.view.content:
            self.view.content = rect
            margin = max(rect.width(), rect.height()) * 5
            self.view.setSceneRect(rect.adjusted(-margin, -margin, margin, margin))
            if self.view.auto_fit:
                self.view.fit_content()
        self.edit_message = message
        self.update_validation()

    def update_validation(self):
        report = self.layer.validate()
        self.invalid = {i for _, i in report.invalid}
        self.apply_button.setEnabled(not report.errors)
        self.status.setText(report.message() or self.edit_message)
        self.redraw()

    def accept(self):
        self.update_validation()
        if self.apply_button.isEnabled():
            super().accept()
