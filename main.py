from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QTabWidget, QFileDialog, QMessageBox,
    QToolBar, QLabel, QInputDialog, QDialog
)

from gui.styles import APP_STYLE
from gui.workspace import PalletWorkspace, TruckWorkspace
from models.project import Project
from storage.project_manager import ensure_projects_root, load_project, save_project
from geometry.dxf_importer import DxfImportError, import_dxf
from gui.dxf_preview_dialog import DxfPreviewDialog
from optimization.rectangular import optimize_rectangular


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.project = Project()
        self.project_dir: Path | None = None
        self.dxf_path: str | None = None
        self.setWindowTitle("Palletization Lab — Новый проект")
        self.resize(1440, 900)
        self.setMinimumSize(1100, 700)

        self.tabs = QTabWidget()
        self.pallet_page = PalletWorkspace()
        self.truck_page = TruckWorkspace()
        self.tabs.addTab(self.pallet_page, "Паллетизация")
        self.tabs.addTab(self.truck_page, "Загрузка автомобиля")
        self.setCentralWidget(self.tabs)

        self._create_actions()
        self._create_toolbar()
        self.pallet_page.import_dxf_button.clicked.connect(self.import_dxf)
        self.pallet_page.preview_dxf_button.clicked.connect(self.preview_dxf)
        self.pallet_page.calculate_button.clicked.connect(self.calculate_pallet)
        self.pallet_page.variant_selector.currentIndexChanged.connect(self.select_pallet_variant)
        self.pallet_variants = []
        self.pallet_variant_mode = "rectangular"
        self.statusBar().showMessage("Готово. Автоматическая раскладка выполняется по прямоугольным габаритам.")
        self._load_into_widgets()

    def _create_actions(self):
        file_menu = self.menuBar().addMenu("Файл")
        self.new_action = QAction("Новый проект", self)
        self.open_action = QAction("Открыть проект…", self)
        self.save_action = QAction("Сохранить", self)
        self.save_as_action = QAction("Сохранить как…", self)
        self.exit_action = QAction("Выход", self)
        self.new_action.triggered.connect(self.new_project)
        self.open_action.triggered.connect(self.open_project)
        self.save_action.triggered.connect(self.save_project)
        self.save_as_action.triggered.connect(self.save_project_as)
        self.exit_action.triggered.connect(self.close)
        for action in (self.new_action, self.open_action, self.save_action, self.save_as_action):
            file_menu.addAction(action)
        file_menu.addSeparator(); file_menu.addAction(self.exit_action)

    def _create_toolbar(self):
        toolbar = QToolBar("Основные действия")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        for action in (self.new_action, self.open_action, self.save_action, self.save_as_action):
            toolbar.addAction(action)
        toolbar.addSeparator()
        toolbar.addWidget(QLabel("  Palletization Lab  |  Прямоугольная раскладка + DXF 3D-контур"))

    def _load_into_widgets(self):
        self.pallet_page.load_project(self.project)
        self.truck_page.load_project(self.project)

    def _collect_from_widgets(self):
        self.pallet_page.write_project(self.project)
        self.truck_page.write_project(self.project)
        return self.project

    def new_project(self):
        name, accepted = QInputDialog.getText(self, "Новый проект", "Название проекта:", text="Новый проект")
        if not accepted:
            return
        self.project = Project(name=name.strip() or "Новый проект")
        self.project_dir = None
        self.dxf_path = None
        self._load_into_widgets()
        self.pallet_page.clear_dxf_geometry()
        self._update_title()
        self.statusBar().showMessage("Создан новый проект.")

    def open_project(self):
        try:
            start = str(ensure_projects_root())
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка доступа", str(exc)); return
        filename, _ = QFileDialog.getOpenFileName(self, "Открыть проект", start, "Проект Palletization Lab (*.json)")
        if not filename:
            return
        try:
            project, folder = load_project(filename)
        except Exception as exc:
            QMessageBox.critical(self, "Не удалось открыть проект", str(exc)); return
        self.project = project
        self.project_dir = folder
        self.dxf_path = project.bundle.dxf_source if project.bundle.dxf_source else None
        self._load_into_widgets()
        self.pallet_page.clear_dxf_geometry()
        if self.dxf_path and Path(self.dxf_path).is_file():
            self._restore_dxf_geometry(show_errors=True)
        self._update_title()
        self.statusBar().showMessage(f"Открыт проект: {project.name}")

    def import_dxf(self):
        start = str(Path(self.dxf_path).parent) if self.dxf_path else str(Path.home())
        filename, _ = QFileDialog.getOpenFileName(
            self, "Импортировать геометрию пачки", start, "DXF (*.dxf)"
        )
        if not filename:
            return
        try:
            result = import_dxf(filename)
        except DxfImportError as exc:
            QMessageBox.warning(self, "Ошибка импорта DXF", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка импорта DXF", f"Непредвиденная ошибка: {exc}")
            return
        dialog = DxfPreviewDialog(result, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        index = dialog.selected_index
        candidate = result.candidates[index]
        self.dxf_path = str(Path(filename).resolve())
        self.project.bundle.dxf_source = self.dxf_path
        self.project.bundle.dxf_candidate_index = index
        self.pallet_page.set_dxf_geometry(self.dxf_path, candidate, index)
        self.pallet_page.bundle_mode.setCurrentIndex(1)
        self.statusBar().showMessage(
            f"DXF загружен: {candidate.length_mm:.1f} × {candidate.width_mm:.1f} мм; площадь {candidate.area_mm2:.1f} мм²"
        )

    def _restore_dxf_geometry(self, show_errors=False):
        if not self.dxf_path:
            return False
        try:
            result = import_dxf(self.dxf_path)
            index = max(0, min(self.project.bundle.dxf_candidate_index, len(result.candidates) - 1))
            candidate = result.candidates[index]
            self.pallet_page.set_dxf_geometry(self.dxf_path, candidate, index)
            if result.warnings:
                self.statusBar().showMessage("DXF загружен с предупреждениями; откройте проверку геометрии.")
            return True
        except Exception as exc:
            if show_errors:
                QMessageBox.warning(self, "Не удалось восстановить геометрию DXF", str(exc))
            return False

    def preview_dxf(self):
        if not self.dxf_path or not Path(self.dxf_path).is_file():
            QMessageBox.information(
                self,
                "Проверка геометрии",
                "Сначала импортируйте DXF-файл с помощью кнопки «Импортировать DXF…»."
            )
            return
        try:
            result = import_dxf(self.dxf_path)
            index = max(0, min(self.pallet_page.dxf_candidate_index, len(result.candidates) - 1))
            dialog = DxfPreviewDialog(result, selected_index=index, parent=self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                candidate = dialog.selected_candidate()
                self.pallet_page.set_dxf_geometry(self.dxf_path, candidate, dialog.selected_index)
                self.project.bundle.dxf_candidate_index = dialog.selected_index
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка проверки DXF", str(exc))

    def calculate_pallet(self):
        self._collect_from_widgets()
        try:
            bundle_height = self.project.bundle.bundle_height_mm
            use_dxf_bounds = self.project.bundle.mode in ("dxf_bounds", "irregular")
            if use_dxf_bounds:
                if self.pallet_page.dxf_geometry is None:
                    raise ValueError("Сначала импортируйте DXF и выберите внешний контур.")
                minx, miny, maxx, maxy = self.pallet_page.dxf_geometry.bounds
                bundle_length = maxx - minx
                bundle_width = maxy - miny
            else:
                bundle_length = self.project.bundle.box_length_mm
                bundle_width = self.project.bundle.box_width_mm

            # Automatic placement always uses axis-aligned bounding rectangles.
            # DXF is retained only as the visual extrusion profile in the 3D view.
            self.pallet_variants = optimize_rectangular(
                pallet_length_mm=self.project.pallet.length_mm,
                pallet_width_mm=self.project.pallet.width_mm,
                base_height_mm=self.project.pallet.base_height_mm,
                max_total_height_mm=self.project.pallet.max_total_height_mm,
                bundle_length_mm=bundle_length,
                bundle_width_mm=bundle_width,
                bundle_height_mm=bundle_height,
                boxes_per_bundle=self.project.bundle.boxes_per_bundle,
                max_overhang_mm=self.project.pallet.max_overhang_mm,
                objective=self.project.optimization.objective,
                alternate_layers=self.project.optimization.alternate_layers,
                minimum_support_percent=self.project.optimization.minimum_support_percent,
            )
            self.pallet_variant_mode = "dxf_bounds" if use_dxf_bounds else "rectangular"
        except ValueError as exc:
            QMessageBox.warning(self, "Невозможно рассчитать укладку", str(exc))
            return
        if not self.pallet_variants:
            QMessageBox.information(self, "Результат", "Не удалось найти допустимую схему размещения.")
            return
        selector = self.pallet_page.variant_selector
        selector.blockSignals(True)
        selector.clear()
        for variant in self.pallet_variants:
            selector.addItem(
                f"{variant.name}: {variant.total_bundles} пачек / {variant.bundles_per_layer} на слое"
                + (" / A-B" if variant.alternating_used else ""),
                selector.count(),
            )
        selector.setCurrentIndex(0)
        selector.setEnabled(True)
        selector.blockSignals(False)
        result_key = "rectangular_variants"
        self.project.results[result_key] = [v.to_dict() for v in self.pallet_variants]
        self.project.results["selected_pallet_variant"] = 0
        self.select_pallet_variant(0)
        best = self.pallet_variants[0]
        if best.max_overhang_mm > 1e-7:
            self.statusBar().showMessage(
                f"Расчёт завершён. Использован свес {best.max_overhang_mm:.1f} мм "
                f"(разрешено до {self.project.pallet.max_overhang_mm:.1f} мм)."
            )
        else:
            self.statusBar().showMessage(f"Расчёт завершён без свеса. Найдено вариантов: {len(self.pallet_variants)}")

    def select_pallet_variant(self, index: int):
        if not self.pallet_variants or index < 0 or index >= len(self.pallet_variants):
            return
        variant = self.pallet_variants[index]
        values = [
            str(variant.bundles_per_layer),
            str(variant.layers),
            str(variant.total_bundles),
            str(variant.total_boxes),
            f"{variant.total_height_mm:.1f} мм",
            f"{variant.fill_percent:.1f} %",
            (f"{variant.max_overhang_mm:.1f} мм "
             f"(лев./прав.: {variant.overhang_left_mm:.1f}/{variant.overhang_right_mm:.1f}; "
             f"перед./зад.: {variant.overhang_front_mm:.1f}/{variant.overhang_back_mm:.1f})"),
            f"{variant.overhang_area_mm2 / 1_000_000:.3f} м²",
            f"{variant.minimum_support_percent:.1f} %" + (" (A/B)" if variant.alternating_used else " (одинаковые слои)"),
        ]
        table = self.pallet_page.results_table
        for row, value in enumerate(values):
            from PySide6.QtWidgets import QTableWidgetItem
            table.setItem(row, 1, QTableWidgetItem(value))
        if self.pallet_variant_mode == "dxf_bounds" and self.pallet_page.dxf_geometry is not None:
            self.pallet_page.viewport.set_dxf_rectangular_layout(variant, self.pallet_page.dxf_geometry)
        else:
            self.pallet_page.viewport.set_pallet_layout(variant)
        self.project.results["selected_pallet_variant"] = index

    def save_project(self):
        self._collect_from_widgets()
        if self.project_dir is None:
            self.save_project_as()
            return
        self._save_to(self.project_dir)

    def save_project_as(self):
        self._collect_from_widgets()
        try:
            root = ensure_projects_root()
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка доступа", str(exc)); return
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку проекта", str(root))
        if not folder:
            return
        self._save_to(Path(folder))

    def _save_to(self, folder: Path):
        try:
            output = save_project(self.project, folder, self.dxf_path)
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка сохранения", str(exc)); return
        self.project_dir = Path(folder)
        if self.dxf_path:
            copied = self.project_dir / "geometry" / Path(self.dxf_path).name
            if copied.is_file():
                self.dxf_path = str(copied.resolve())
                self.project.bundle.dxf_source = str(Path("geometry") / copied.name)
        self._update_title()
        self.statusBar().showMessage(f"Проект сохранён: {output}")

    def _update_title(self):
        self.setWindowTitle(f"Palletization Lab — {self.project.name}")


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Palletization Lab")
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLE)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
