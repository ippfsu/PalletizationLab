from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPainter, QPainterPath, QPen, QBrush, QPolygonF
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QPushButton,
    QGraphicsView, QGraphicsScene, QPlainTextEdit, QDialogButtonBox,
    QGroupBox, QFormLayout
)
from PySide6.QtCore import QPointF

from geometry.dxf_importer import DxfImportResult


class PolygonPreview(QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setBackgroundBrush(QBrush(Qt.GlobalColor.white))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)

    def show_geometry(self, geometry):
        self._scene.clear()
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)

        def add_ring(coords):
            if not coords:
                return
            points = [QPointF(float(x), -float(y)) for x, y in coords]
            polygon = QPolygonF(points)
            path.addPolygon(polygon)
            path.closeSubpath()

        add_ring(geometry.exterior.coords)
        for ring in geometry.interiors:
            add_ring(ring.coords)

        self._scene.addPath(path, QPen(Qt.GlobalColor.darkBlue, 0), QBrush(Qt.GlobalColor.cyan))
        bounds = path.boundingRect()
        if bounds.isValid():
            margin = max(bounds.width(), bounds.height()) * 0.06 or 1.0
            self._scene.setSceneRect(bounds.adjusted(-margin, -margin, margin, margin))
            self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._scene.sceneRect().isNull():
            self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


class DxfPreviewDialog(QDialog):
    def __init__(self, result: DxfImportResult, selected_index: int | None = None, parent=None):
        super().__init__(parent)
        self.result = result
        if selected_index is None:
            selected_index = result.preferred_index
        self.selected_index = max(0, min(selected_index, len(result.candidates) - 1))
        self.setWindowTitle("Проверка геометрии DXF")
        self.resize(900, 680)

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.candidate_combo = QComboBox()
        for i, candidate in enumerate(result.candidates, start=1):
            self.candidate_combo.addItem(f"Контур {i} — {candidate.length_mm:.1f} × {candidate.width_mm:.1f} мм")
        self.candidate_combo.setCurrentIndex(self.selected_index)
        top.addWidget(QLabel("Выберите внешний контур:"))
        top.addWidget(self.candidate_combo, 1)
        root.addLayout(top)

        content = QHBoxLayout()
        self.preview = PolygonPreview()
        content.addWidget(self.preview, 3)

        info_box = QGroupBox("Параметры контура")
        info_form = QFormLayout(info_box)
        self.area_label = QLabel()
        self.length_label = QLabel()
        self.width_label = QLabel()
        self.holes_label = QLabel()
        self.entities_label = QLabel(str(result.entity_count))
        info_form.addRow("Площадь материала", self.area_label)
        info_form.addRow("Габаритная длина", self.length_label)
        info_form.addRow("Габаритная ширина", self.width_label)
        info_form.addRow("Отверстия", self.holes_label)
        info_form.addRow("Обработано сущностей", self.entities_label)
        content.addWidget(info_box, 1)
        root.addLayout(content, 1)

        warning_box = QGroupBox("Диагностика импорта")
        warning_layout = QVBoxLayout(warning_box)
        self.warning_text = QPlainTextEdit()
        self.warning_text.setReadOnly(True)
        self.warning_text.setMaximumHeight(125)
        self.warning_text.setPlainText("\n".join(result.warnings) if result.warnings else "Ошибок и предупреждений не обнаружено.")
        warning_layout.addWidget(self.warning_text)
        open_source = QPushButton("Открыть исходный DXF во внешнем редакторе")
        open_source.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(result.source_path)))
        warning_layout.addWidget(open_source, alignment=Qt.AlignmentFlag.AlignLeft)
        root.addWidget(warning_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Использовать выбранный контур")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.candidate_combo.currentIndexChanged.connect(self._update_candidate)
        self._update_candidate(self.selected_index)

    def _update_candidate(self, index: int):
        if index < 0 or index >= len(self.result.candidates):
            return
        self.selected_index = index
        candidate = self.result.candidates[index]
        self.preview.show_geometry(candidate.geometry)
        self.area_label.setText(f"{candidate.area_mm2:,.2f} мм²".replace(",", " "))
        self.length_label.setText(f"{candidate.length_mm:.2f} мм")
        self.width_label.setText(f"{candidate.width_mm:.2f} мм")
        self.holes_label.setText(str(candidate.holes_count))

    def selected_candidate(self):
        return self.result.candidates[self.selected_index]
