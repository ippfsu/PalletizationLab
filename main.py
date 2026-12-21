from __future__ import annotations

import re
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path

from shapely import box
from PySide6.QtCore import QStandardPaths, QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QTabWidget, QFileDialog, QMessageBox,
    QInputDialog, QDialog
)

from gui.styles import APP_STYLE
from gui.calculation_worker import CalculationProgress, CalculationWorker
from gui.defaults import DefaultsDialog, read_defaults
from gui.mixed import MixedPage
from gui.workspace import PalletWorkspace, TruckWorkspace
from models.project import Project
from storage.results import single_key, capture, read_truck
from storage.project_manager import ensure_projects_root, load_project, save_project
from geometry.dxf_importer import DxfImportError, import_dxf
from gui.dxf_preview_dialog import DxfPreviewDialog
from gui.manual_layer_dialog import ManualLayerDialog
from models.manual_layer import ManualLayer
from optimization.box_order import BoxOrder, load_boxes
from visualization.box_order import order_scene
from optimization.polygonal import optimize_polygonal
from optimization.polygonal_stack import optimize_polygonal_stack
from optimization.rectangular import RectPackingVariant, optimize_rectangular
from optimization.truck import LoadedPallet, optimize_truck, optimize_order_truck
from visualization.pallet_scene import prepare_pallet_scene


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.defaults = read_defaults()
        QApplication.instance().setProperty("show_strap", self.defaults["show_strap"])
        self.project = Project.from_dict(self.defaults)
        self.row_defaults = self.defaults["mixed"]
        self.project_file: Path | None = None
        self.dxf_path = self.project.bundle.dxf_source
        self.calculation = None
        self.calculation_dialog = None
        self.close_after_calculation = False
        self.restore_steps = []
        self.resize(1440, 900)
        self.setMinimumSize(1100, 700)

        self.tabs = QTabWidget()
        self.pallet_page = PalletWorkspace()
        self.truck_page = TruckWorkspace()
        self.tabs.addTab(self.pallet_page, "Паллетизация")
        self.mixed_page = MixedPage(self)
        self.tabs.addTab(self.mixed_page, "Сборный груз")
        self.tabs.addTab(self.truck_page, "Загрузка автомобиля")
        self.setCentralWidget(self.tabs)

        self._create_actions()
        self.pallet_page.import_dxf_button.clicked.connect(self.import_dxf)
        self.pallet_page.preview_dxf_button.clicked.connect(self.preview_dxf)
        self.pallet_page.add_to_mixed.clicked.connect(lambda: self.mixed_page.add(from_pallet=True))
        self.pallet_page.calculate_button.clicked.connect(self.calculate_pallet)
        self.pallet_page.manual_button.clicked.connect(lambda: self.edit_manual_layer())
        self.pallet_page.edit_variant.clicked.connect(lambda: self.edit_manual_layer(from_variant=True))
        self.truck_page.calculate.clicked.connect(self.calculate_truck)
        from gui.truck_export import card_dialog
        self.truck_page.export.triggered.connect(self.export_truck)
        self.truck_page.export_card.triggered.connect(lambda: card_dialog(self))
        self.pallet_page.export_card.clicked.connect(self.export_card)
        self.pallet_page.export_layers.clicked.connect(self.export_layers)
        self.pallet_page.variant_selector.currentIndexChanged.connect(self.select_pallet_variant)
        self.box_template = None
        self.card_variant = None
        self.pallet_page.export_card.setEnabled(False)
        self.pallet_page.export_layers.setEnabled(False)
        self.pallet_page.box_quantity.valueChanged.connect(self.update_box_order)
        self.pallet_page.order_selector.currentIndexChanged.connect(self.preview_order)
        self.truck_page.height.valueChanged.connect(self.update_box_order)
        self.pallet_variants = []
        self.pallet_variant_mode = "rectangular"
        self.statusBar().showMessage("Готово. Выберите геометрию пачки и способ расчёта.")
        self._load_into_widgets()
        self.tabs.currentChanged.connect(self._update_title)
        self._update_title()
        self._load_default_dxf()
        page = self.pallet_page
        for field in (page.pallet_length, page.pallet_width, page.base_height, page.support):
            field.valueChanged.connect(self.mixed_page.reset_result)
            field.valueChanged.connect(self.mark_single_stale)
        page.split_overhang.toggled.connect(self.mark_single_stale)
        for field in (page.box_length, page.box_width, page.boxes_count, page.single_height,
                      page.max_height, page.max_overhang, page.width_overhang):
            field.valueChanged.connect(self.mark_single_stale)
        for signal in (page.layer_mode.currentIndexChanged, page.allow_loss.toggled, page.alternate.toggled):
            signal.connect(self.mark_single_stale)
            signal.connect(self.mixed_page.reset_result)
        page.mirror_enabled.toggled.connect(self.mark_single_stale)
        page.bundle_mode.currentIndexChanged.connect(self.mark_single_stale)
        page.objective.currentIndexChanged.connect(self.mark_single_stale)

    def mark_single_stale(self):
        if self.box_template is None:
            return
        # Keep the last drawing visible when a replacement calculation is cancelled.
        self.box_template = None
        self.card_variant = None
        self.pallet_page.export_card.setEnabled(False)
        self.pallet_page.export_layers.setEnabled(False)
        self.pallet_page.variant_selector.setEnabled(False)
        self.pallet_page.edit_variant.setEnabled(False)
        self.pallet_page.order_selector.hide()
        self.pallet_page.order_summary.setText("Параметры изменены. Пересчитайте паллету.")
        if not self.truck_page.mixed_source:
            self.truck_page.set_loaded_pallet(None)

    def _load_default_dxf(self):
        if self.dxf_path and not self._restore_dxf_geometry():
            self.project.bundle.dxf_source = self.dxf_path = None
            self.pallet_page.clear_dxf_geometry()
            self.statusBar().showMessage("Исходный DXF недоступен. Выберите файл в настройках.")

    def edit_defaults(self):
        dialog = DefaultsDialog(self.defaults, self)
        if dialog.exec():
            changed = self.defaults["show_strap"] != dialog.data["show_strap"]
            self.defaults = dialog.data
            if changed:
                QApplication.instance().setProperty("show_strap", self.defaults["show_strap"])
                self.pallet_page.viewport.refresh_straps()
                self.mixed_page.view.refresh_straps()
            self.statusBar().showMessage("Умолчания сохранены.")

    def _create_actions(self):
        file_menu = self.menuBar().addMenu("Файл")
        self.new_action = QAction("Новый проект", self)
        self.open_action = QAction("Открыть проект…", self)
        self.save_action = QAction("Сохранить", self)
        self.save_as_action = QAction("Сохранить как…", self)
        self.exit_action = QAction("Выход", self)
        self.new_action.setShortcut("Ctrl+N")
        self.open_action.setShortcut("Ctrl+O")
        self.save_action.setShortcut("Ctrl+S")
        self.save_as_action.setShortcut("Ctrl+Shift+S")
        self.new_action.triggered.connect(self.new_project)
        self.open_action.triggered.connect(self.open_project)
        self.save_action.triggered.connect(self.save_project)
        self.save_as_action.triggered.connect(self.save_project_as)
        self.exit_action.triggered.connect(self.close)
        for action in (self.new_action, self.open_action, self.save_action, self.save_as_action):
            file_menu.addAction(action)
        from gui.batch import batch_dialog
        from gui.page_setup import configure
        from gui.pdf_export import document_menu, export_dialog, png_dialog
        from gui.preview import preview_dialog
        from reports.layout import Sheet

        self.sheet = Sheet()
        file_menu.addSeparator()
        self.sheet_action = file_menu.addAction("Параметры листа…")
        self.sheet_action.triggered.connect(lambda: configure(self))
        self.preview_menu = document_menu(self, file_menu, "Просмотр и печать", preview_dialog)
        self.png_menu = document_menu(self, file_menu, "Экспорт PNG", png_dialog)
        self.pdf_menu = document_menu(self, file_menu, "Экспорт PDF", export_dialog)
        self.batch_action = file_menu.addAction("Пакетный экспорт…")
        self.batch_action.triggered.connect(lambda: batch_dialog(self))
        file_menu.addSeparator()
        file_menu.addAction(self.exit_action)
        menu = self.menuBar().addMenu("Настройки")
        self.defaults_action = menu.addAction("Редактировать умолчания…")
        self.defaults_action.triggered.connect(self.edit_defaults)

    def _load_into_widgets(self):
        self.pallet_page.load_project(self.project)
        self.truck_page.load_project(self.project)
        self.mixed_page.load()

    def _collect_from_widgets(self):
        self.pallet_page.write_project(self.project)
        self.truck_page.write_project(self.project)
        return self.project

    def new_project(self):
        name, accepted = QInputDialog.getText(self, "Новый проект", "Название проекта:", text=self.defaults["name"])
        if not accepted:
            return
        self.project = Project.from_dict(self.defaults)
        self.row_defaults = self.defaults["mixed"]
        self.project.name = name.strip() or self.defaults["name"]
        self.project_file = None
        self.dxf_path = self.project.bundle.dxf_source
        self.pallet_page.clear_dxf_geometry()
        self._load_into_widgets()
        self.clear_pallet_results()
        self._update_title()
        self.statusBar().showMessage("Создан новый проект.")
        self._load_default_dxf()

    def open_project(self):
        start = str(self.project_dialog_directory())
        filename, _ = QFileDialog.getOpenFileName(self, "Открыть проект", start, "Проект Palletization Lab (*.json)")
        if not filename:
            return
        try:
            project, _ = load_project(filename)
        except Exception as exc:
            QMessageBox.critical(self, "Не удалось открыть проект", str(exc)); return
        self.project = project
        self.row_defaults = self.defaults["mixed"]
        self.project_file = Path(filename).resolve()
        self.dxf_path = project.bundle.dxf_source if project.bundle.dxf_source else None
        self.clear_pallet_results()
        self._load_into_widgets()
        self.pallet_page.clear_dxf_geometry()
        if self.dxf_path:
            self._restore_dxf_geometry(show_errors=True)
        self.statusBar().showMessage(f"Открыт проект: {project.name}")
        self.restore_steps = [self.restore_pallet_results, self.restore_preview]
        if "mixed" in project.results:
            self.restore_steps.append(self.mixed_page.restore)
        self.restore_steps.append(self.restore_truck)
        self.continue_restore()
        self._update_title()

    def view_setting(self, key):
        view = self.project.results.get("view")
        value = view.get(key) if isinstance(view, dict) else None
        return value if type(value) is int and 0 <= value < 2**31 else 0

    def restore_preview(self):
        if self.box_template:
            page = self.pallet_page
            preview = self.view_setting("preview")
            if preview < page.order_selector.count():
                page.order_selector.setCurrentIndex(preview)
            page.viewport.layer_selector.setValue(self.view_setting("layer"))

    def restore_truck(self):
        self.tabs.setCurrentIndex(self.view_setting("tab"))
        truck = self.truck_page
        view = self.project.results.get("view")
        if isinstance(view, dict) and view.get("mixed") is False and truck.mixed_source and self.box_template:
            self.update_box_order(force=True)
            self.restore_preview()
        if "truck" in self.project.results and truck.loaded_pallet is not None:
            truck.show_layout(read_truck(self.project, truck.mixed_source))

    def continue_restore(self):
        # Each scene needs its own worker. Start the next only after the previous dialog closes.
        while self.restore_steps and self.calculation is None:
            step = self.restore_steps.pop(0)
            try:
                step()
            except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                self.statusBar().showMessage(f"Часть результатов пропущена: {exc}")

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
        if self.pallet_page.bundle_mode.currentData() not in ("polygonal", "polygonal_stack"):
            self.pallet_page.bundle_mode.setCurrentIndex(1)
        self.invalidate_geometry_results()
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
                current = self.pallet_page.dxf_geometry
                self.pallet_page.set_dxf_geometry(self.dxf_path, candidate, dialog.selected_index)
                if current is None or not candidate.geometry.equals_exact(current, 0):
                    self.invalidate_geometry_results()
                self.project.bundle.dxf_candidate_index = dialog.selected_index
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка проверки DXF", str(exc))

    def clear_pallet_results(self):
        self.box_template = None
        self.card_variant = None
        self.pallet_page.export_card.setEnabled(False)
        self.pallet_page.export_layers.setEnabled(False)
        self.box_scene = None
        self.pallet_page.order_summary.clear()
        self.pallet_page.order_selector.hide()
        self.truck_page.set_loaded_pallet(None)
        self.pallet_variants = []
        self.populate_variants()
        self.pallet_page.viewport.clear_layout()
        self.show_pallet_values(["—"] * self.pallet_page.results_table.rowCount())

    def invalidate_geometry_results(self):
        self.project.results.pop("single_v1", None)
        self.project.results.pop("rectangular_variants", None)
        self.project.results.pop("selected_pallet_variant", None)
        self.project.manual_active = False
        self.clear_pallet_results()

    def populate_variants(self, selected=0):
        selector = self.pallet_page.variant_selector
        previous = selector.blockSignals(True)
        selector.clear()
        if self.pallet_variants:
            for variant in self.pallet_variants:
                suffix = " / A-B" if variant.alternating_used else ""
                selector.addItem(
                    f"{variant.name}: {variant.total_bundles} пачек / "
                    f"{variant.bundles_per_layer} на слое{suffix}"
                )
            selector.setCurrentIndex(selected)
        else:
            selector.addItem("Варианты укладки появятся после расчёта")
        selector.setEnabled(bool(self.pallet_variants))
        self.pallet_page.edit_variant.setEnabled(bool(self.pallet_variants))
        selector.blockSignals(previous)

    def restore_pallet_results(self):
        self.clear_pallet_results()
        if self.project.manual_active:
            try:
                self.show_manual_layer(self.manual_layer())
            except ValueError as exc:
                QMessageBox.warning(self, "Не удалось восстановить ручную схему", str(exc))
            return
        stored = self.project.results.get("rectangular_variants", [])
        if not stored:
            return
        try:
            self.pallet_variant_mode = self.project.results.get("pallet_variant_mode", self.project.bundle.mode)
            if self.pallet_variant_mode in ("dxf_bounds", "irregular", "polygonal", "polygonal_stack"):
                if self.pallet_page.dxf_geometry is None:
                    return
                if self.pallet_variant_mode == "irregular":
                    self.pallet_variant_mode = "dxf_bounds"
            variants = [RectPackingVariant.from_dict(item) for item in stored]
            selected = max(0, min(len(variants) - 1, int(self.project.results.get("selected_pallet_variant", 0))))
        except (ValueError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, "Не удалось восстановить укладку", str(exc))
            return
        self.pallet_variants = variants
        self.populate_variants(selected)
        self.select_pallet_variant(selected)

    def manual_layer(self):
        bundle = self.project.bundle
        geometry = self.pallet_page.dxf_geometry
        if bundle.mode == "rectangular":
            geometry = box(0, 0, bundle.box_length_mm, bundle.box_width_mm)
        if geometry is None:
            raise ValueError("Сначала импортируйте DXF и выберите внешний контур.")
        layer = ManualLayer(geometry, self.project.pallet, bundle, self.project.manual_layer,
                            levels=self.project.manual_levels, optimization=self.project.optimization)
        layer.rectangular = bundle.mode == "rectangular"
        return layer

    def edit_manual_layer(self, from_variant=False):
        self._collect_from_widgets()
        try:
            layer = self.manual_layer()
        except ValueError as exc:
            QMessageBox.warning(self, "Ручная укладка", str(exc))
            return
        if from_variant:
            index = self.pallet_page.variant_selector.currentIndex()
            if self.box_template is None or not 0 <= index < len(self.pallet_variants):
                return
            layer.import_variant(self.pallet_variants[index])
        dialog = ManualLayerDialog(layer, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.show_manual_layer(layer)

    def show_manual_layer(self, layer):
        def prepare(_result, *, control):
            scene = prepare_pallet_scene(layer, geometry=layer.geometry, manual=True, control=control)
            return scene, layer.summary(), layer.warnings()

        layer.z = 0
        if not layer.placements:
            self.apply_manual_scene(layer, None, None, "")
            return
        self.start_calculation("Ручная укладка", None,
                               lambda _result, _reason, prepared: self.apply_manual_scene(layer, *prepared),
                               prepare=prepare)

    def apply_manual_scene(self, layer, scene, summary, warnings):
        if scene is None:
            self.clear_pallet_results()
        else:
            self.pallet_page.viewport.show_pallet_scene(scene)
            self.pallet_variants = []
            self.populate_variants()
        self.project.manual_levels = layer.layer_placements
        self.project.manual_layer = layer.groups[0]
        self.project.manual_active = bool(layer.groups[0])
        self.project.results.pop("rectangular_variants", None)
        self.project.results.pop("single_v1", None)
        if scene is None:
            self.statusBar().showMessage("Ручная схема пуста.")
            return
        fill, edges, area, support = summary
        self.show_pallet_values([
            str(layer.bundles_per_layer),
            str(layer.layers),
            str(layer.total_bundles),
            str(layer.total_bundles * layer.boxes_per_bundle),
            f"{layer.base_height_mm + layer.layers * layer.bundle_height_mm:.1f} мм",
            f"{fill:.1f} %",
            self.format_overhang(max(edges), *edges),
            f"{area / 1_000_000:.3f} м²",
            f"{support:.1f} % (нижний слой на паллете)",
        ])
        left, right, front, back = edges
        self.set_box_template(layer, LoadedPallet(
            layer.pallet_length_mm + left + right,
            layer.pallet_width_mm + front + back,
            layer.base_height_mm + layer.layers * layer.bundle_height_mm,
            layer.total_bundles * layer.boxes_per_bundle,
        ), warning=warnings)
        self.statusBar().showMessage(warnings or "Ручная схема применена.")

    @staticmethod
    def format_overhang(maximum, left, right, front, back):
        return (f"{maximum:.1f} мм (лев./прав.: {left:.1f}/{right:.1f}; "
                f"перед./зад.: {front:.1f}/{back:.1f})")

    def show_pallet_values(self, values):
        table = self.pallet_page.results_table
        for row in range(5, table.rowCount()):
            table.setRowHidden(row, len(values) <= row or values[row] == "—")
        for row, value in enumerate(values):
            table.item(row, 1).setText(value)
            table.item(row, 1).setToolTip(value)
        table.resizeRowsToContents()

    def start_calculation(self, title, calculate, on_result, *, prepare=None, on_cancel=None):
        if self.calculation is not None:
            return
        worker = CalculationWorker(self, calculate, self.project.optimization.time_limit_seconds, prepare)
        dialog = CalculationProgress(self, title, worker)
        self.calculation = worker
        self.calculation_dialog = dialog
        self.calculation_result_handler = on_result
        self.calculation_cancel_handler = on_cancel
        worker.finished.connect(self.finish_calculation)
        dialog.show()
        worker.start()

    def finish_calculation(self):
        worker, dialog = self.calculation, self.calculation_dialog
        if worker.prepare and worker.scene is not None and not worker.cancelled and worker.error is None:
            dialog.update_progress(96, "Вывод 3D-модели")
            # Let Qt repaint and process a pending Cancel before submitting the frame.
            QTimer.singleShot(0, self.present_calculation)
        else:
            self.present_calculation()

    def present_calculation(self):
        worker, dialog = self.calculation, self.calculation_dialog
        error = worker.error
        try:
            if self.close_after_calculation:
                pass
            elif worker.cancelled and worker.prepare:
                if self.calculation_cancel_handler:
                    self.calculation_cancel_handler()
                self.statusBar().showMessage("Операция отменена. Сохранена предыдущая сцена.")
            elif error is None:
                if worker.prepare:
                    self.calculation_result_handler(worker.result, worker.control.stop_reason, worker.scene)
                else:
                    self.calculation_result_handler(worker.result, worker.control.stop_reason)
                dialog.update_progress(100, "Готово")
        except Exception as exc:
            error = exc
        finally:
            self.calculation = self.calculation_dialog = None
            title = dialog.windowTitle()
            dialog.accept()
            dialog.deleteLater()
            worker.deleteLater()
        if self.close_after_calculation:
            self.close()
        elif error is not None:
            QMessageBox.warning(self, title, str(error))
        if not self.close_after_calculation:
            self.continue_restore()

    def closeEvent(self, event):
        if self.calculation is not None:
            event.ignore()
            self.close_after_calculation = True
            self.calculation_dialog.reject()
            return
        super().closeEvent(event)

    def calculate_pallet(self):
        if self.calculation is not None:
            return
        self._collect_from_widgets()
        try:
            bundle_height = self.project.bundle.bundle_height_mm
            use_dxf_bounds = self.project.bundle.mode in ("dxf_bounds", "irregular", "polygonal", "polygonal_stack")
            if use_dxf_bounds:
                if self.pallet_page.dxf_geometry is None:
                    raise ValueError("Сначала импортируйте DXF и выберите внешний контур.")
                minx, miny, maxx, maxy = self.pallet_page.dxf_geometry.bounds
                bundle_length = maxx - minx
                bundle_width = maxy - miny
            else:
                bundle_length = self.project.bundle.box_length_mm
                bundle_width = self.project.bundle.box_width_mm

            mode = self.project.bundle.mode
            if mode in ("polygonal", "polygonal_stack"):
                optimizer = optimize_polygonal_stack if mode == "polygonal_stack" else optimize_polygonal
                solver = partial(optimizer, geometry=self.pallet_page.dxf_geometry,
                                 mirror_enabled=self.project.bundle.mirror_enabled)
            else:
                mode = "dxf_bounds" if use_dxf_bounds else "rectangular"
                solver = partial(optimize_rectangular, material=self.pallet_page.dxf_geometry if use_dxf_bounds else None)
            calculate = partial(
                solver,
                pallet_length_mm=self.project.pallet.length_mm,
                pallet_width_mm=self.project.pallet.width_mm,
                base_height_mm=self.project.pallet.base_height_mm,
                max_total_height_mm=self.project.pallet.max_total_height_mm,
                bundle_length_mm=bundle_length,
                bundle_width_mm=bundle_width,
                bundle_height_mm=bundle_height,
                boxes_per_bundle=self.project.bundle.boxes_per_bundle,
                max_overhang_mm=self.project.pallet.max_overhang_mm,
                width_overhang_mm=self.project.pallet.width_overhang_mm,
                objective=self.project.optimization.objective,
                layer_mode=self.project.optimization.layer_mode,
                allow_capacity_loss=self.project.optimization.allow_capacity_loss,
                alternate_layers=self.project.optimization.alternate_layers,
                minimum_support_percent=self.project.optimization.minimum_support_percent,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Невозможно рассчитать укладку", str(exc))
            return
        geometry = self.pallet_page.dxf_geometry if use_dxf_bounds else None

        def prepare(variants, *, control):
            if not variants:
                return None
            scene = prepare_pallet_scene(variants[0], geometry=geometry, control=control)
            saved = []
            for variant in variants:
                control.checkpoint()
                saved.append(variant.to_dict(compact=True))
            return scene, variants[0].display_metrics(), saved

        self.start_calculation("Расчёт и отрисовка укладки", calculate,
                               partial(self.show_calculated_pallet, mode), prepare=prepare)

    def show_calculated_pallet(self, mode, variants, stop_reason, prepared):
        if not variants:
            if stop_reason:
                self.statusBar().showMessage(f"{stop_reason} Новая допустимая схема не найдена.")
            else:
                self.statusBar().showMessage("Не удалось найти допустимую схему размещения.")
            return
        scene, metrics, saved = prepared
        self.pallet_page.viewport.show_pallet_scene(scene)
        self.pallet_variants = variants
        self.pallet_variant_mode = mode
        self.project.manual_active = False
        self.populate_variants()
        self.project.results["rectangular_variants"] = saved
        self.project.results["pallet_variant_mode"] = self.pallet_variant_mode
        self.show_variant_details(0, metrics)
        best = metrics
        if stop_reason:
            self.statusBar().showMessage(f"{stop_reason} Показана лучшая найденная схема.")
        elif self.project.pallet.width_overhang_mm is not None:
            p = self.project.pallet
            self.statusBar().showMessage(f"Расчёт завершён. Свес (+) / отступ (−) по длине {p.max_overhang_mm:g} мм,"
                                         f" по ширине {p.overhang_y:g} мм.")
        elif self.project.pallet.max_overhang_mm < 0:
            self.statusBar().showMessage(
                f"Расчёт завершён. Отступ от каждого края не менее {-self.project.pallet.max_overhang_mm:g} мм."
            )
        elif best.max_overhang_mm > 1e-7:
            self.statusBar().showMessage(
                f"Расчёт завершён. Использован свес {best.max_overhang_mm:.1f} мм "
                f"(разрешено до {self.project.pallet.max_overhang_mm:.1f} мм)."
            )
        else:
            self.statusBar().showMessage(f"Расчёт завершён без свеса. Найдено вариантов: {len(self.pallet_variants)}")

    def select_pallet_variant(self, index: int):
        if self.calculation is not None or not 0 <= index < len(self.pallet_variants):
            return
        variant = self.pallet_variants[index]
        geometry = self.pallet_page.dxf_geometry if self.pallet_variant_mode in ("dxf_bounds", "polygonal", "polygonal_stack") else None
        previous = self.project.results.get("selected_pallet_variant", 0)

        def prepare(_result, *, control):
            return prepare_pallet_scene(variant, geometry=geometry, control=control), variant.display_metrics()

        def apply(_result, _reason, prepared):
            scene, metrics = prepared
            self.pallet_page.viewport.show_pallet_scene(scene)
            self.show_variant_details(index, metrics)

        self.start_calculation("Отрисовка варианта", None, apply, prepare=prepare,
                               on_cancel=lambda: self.populate_variants(previous))

    def show_variant_details(self, index, metrics):
        variant = self.pallet_variants[index]
        values = [
            str(variant.bundles_per_layer),
            str(variant.layers),
            str(variant.total_bundles),
            str(variant.total_boxes),
            f"{variant.total_height_mm:.1f} мм",
            f"{metrics.fill_percent:.1f} %",
            self.format_overhang(metrics.max_overhang_mm, metrics.overhang_left_mm,
                                 metrics.overhang_right_mm, metrics.overhang_front_mm,
                                 metrics.overhang_back_mm),
            f"{metrics.overhang_area_mm2 / 1_000_000:.3f} м²",
            f"{variant.minimum_support_percent:.1f} %" + (" (один слой)" if variant.polygonal else " (A/B)" if variant.alternating_used else " (одинаковые слои)"),
        ]
        if variant.stack_note and variant.pallet_support_percent is None:
            values.extend(["—", variant.stack_note])
        if variant.pallet_support_percent is not None:
            values[-1] = f"{variant.minimum_support_percent:.2f} % между слоями"
            values.extend([f"{variant.pallet_support_percent:.2f} %", variant.stack_note])
        self.show_pallet_values(values)
        self.project.results["selected_pallet_variant"] = index
        self.set_box_template(variant, LoadedPallet(
            variant.pallet_length_mm + metrics.overhang_left_mm + metrics.overhang_right_mm,
            variant.pallet_width_mm + metrics.overhang_front_mm + metrics.overhang_back_mm,
            variant.total_height_mm,
            variant.total_boxes,
        ))

    def set_box_template(self, variant, pallet, *, warning=""):
        self.dxf_path = self.dxf_path or self.pallet_page.dxf_source_path
        self.project.bundle.dxf_source = self.dxf_path
        self.project.results["single_v1"] = single_key(self.project)
        self.box_template = BoxOrder(pallet, variant.base_height_mm, variant.bundles_per_layer,
                                     variant.bundle_height_mm, variant.boxes_per_bundle,
                                     layer_sizes=getattr(variant, "layer_sizes", ()))
        self.card_variant = variant
        self.card_warning = warning
        self.pallet_page.export_card.setEnabled(True)
        self.pallet_page.export_layers.setEnabled(True)
        self.box_scene = self.pallet_page.viewport.full_scene
        table = self.pallet_page.results_table
        self.template_stats = [table.item(i, 1).text() if not table.isRowHidden(i) else "—"
                               for i in range(5, table.rowCount())]
        self.update_box_order(force=True)

    def update_box_order(self, *_args, force=False):
        if self.box_template is None:
            return
        page, truck = self.pallet_page, self.truck_page
        quantity = page.box_quantity.value()
        order = replace(self.box_template, quantity=quantity)
        self.box_plan = order.for_height(truck.height.value()) or order
        plan = self.box_plan
        selector = page.order_selector
        selector.blockSignals(True)
        selector.clear()
        if not quantity or quantity >= plan.template.boxes:
            selector.addItem("Полная паллета", plan.template.boxes)
        if quantity % plan.template.boxes:
            selector.addItem(f"Последняя паллета №{plan.pallet_count}", plan.last.boxes)
        selector.blockSignals(False)
        selector.setVisible(selector.count() > 1)
        if quantity:
            summary = (f"Заказ · {quantity} коробок, паллет · {plan.pallet_count}\n"
                       f"Последняя паллета · {plan.last.boxes} коробок")
            if quantity % plan.per_bundle:
                summary += f"\nНеполная пачка · {quantity % plan.per_bundle} коробок"
        else:
            summary = "Максимальное заполнение одной машины"
        page.order_summary.setText(summary)
        self.preview_order()
        if force or not truck.mixed_source:
            first = plan.load(selector.itemData(0))
            truck.set_loaded_pallet(first)
            truck.box_order = plan
            truck.source.setText(summary + "\n" + truck.source.text())

    def preview_order(self, *_args):
        page = self.pallet_page
        boxes = page.order_selector.currentData()
        if self.box_template is None or not boxes:
            return
        plan = self.box_plan
        scene = order_scene(self.box_scene, boxes, plan)
        if page.viewport.full_scene is not scene:
            page.viewport.show_pallet_scene(scene)
        values = [min(scene.bundles_per_layer, scene.bundle_count), scene.layers,
                  scene.bundle_count, boxes, f"{plan.load(boxes).height_mm:g} мм"]
        # Coverage and support of the full template do not describe an incomplete layer.
        if (scene.bundle_count != self.box_scene.bundle_count if plan.layer_sizes
                else scene.bundle_count % plan.layer_size):
            values.extend(["—"] * len(self.template_stats))
        else:
            values.extend(self.template_stats)
        for row, value in enumerate(values):
            page.results_table.item(row, 1).setText(str(value))
            page.results_table.item(row, 1).setToolTip(str(value))
            if row >= 5:
                page.results_table.setRowHidden(row, value == "—")

    def export_layers(self):
        from gui.pallet_export import layers_dialog
        layers_dialog(self)

    def export_card(self):
        from gui.pallet_export import export_dialog
        export_dialog(self)

    def export_truck(self):
        from gui.truck_export import export_dialog
        export_dialog(self)

    def calculate_truck(self):
        pallet = self.truck_page.loaded_pallet
        if pallet is None or self.calculation is not None:
            return
        self.truck_page.write_project(self.project)
        truck = self.project.truck
        dimensions = dict(length_mm=truck.length_mm, width_mm=truck.width_mm, height_mm=truck.height_mm,
                          gap_mm=truck.gap_mm)
        if self.truck_page.box_order:
            calculate = partial(load_boxes, order=self.truck_page.box_order, **dimensions)
        elif self.truck_page.order_loads:
            calculate = partial(optimize_order_truck, loads=self.truck_page.order_loads, **dimensions)
        else:
            calculate = partial(optimize_truck, count=truck.pallet_count, pallet=pallet, **dimensions)
        self.start_calculation("Загрузка автомобиля", calculate, self.show_calculated_truck)

    def show_calculated_truck(self, result, stop_reason):
        if result.placements or not stop_reason:
            self.truck_page.show_layout(result)
        if stop_reason:
            detail = ("Показана лучшая найденная схема." if result.placements
                      else "Допустимая схема не найдена до остановки.")
            self.statusBar().showMessage(f"{stop_reason} {detail}")

    def save_project(self):
        self._collect_from_widgets()
        if self.project_file is None:
            self.save_project_as()
            return
        self._save_to(self.project_file)

    def project_dialog_directory(self):
        if self.project_file is not None:
            return self.project_file.parent
        try:
            return ensure_projects_root()
        except OSError:
            return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation))

    def save_project_as(self):
        self._collect_from_widgets()
        root = self.project_dialog_directory()
        default_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", self.project.name).strip(" .")
        dialog = QFileDialog(self, "Сохранить проект как", str(root), "Проект Palletization Lab (*.json)")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setFileMode(QFileDialog.FileMode.AnyFile)
        dialog.setDefaultSuffix("json")
        dialog.selectFile(self.project_file.name if self.project_file else f"{default_name or 'Проект'}.json")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._save_to(Path(dialog.selectedFiles()[0]))

    def _save_to(self, filename: Path):
        try:
            self._collect_from_widgets()
            capture(self)
            output = save_project(self.project, filename.parent, self.dxf_path, filename=filename.name)
            saved_project, _ = load_project(output)
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка сохранения", str(exc))
            return
        previous_title = self.project_title
        self.project_file = output.resolve()
        for row, saved in zip(self.project.order, saved_project.order):
            row.bundle.dxf_source = saved.bundle.dxf_source
        if self.dxf_path:
            self.dxf_path = saved_project.bundle.dxf_source
            self.project.bundle.dxf_source = self.dxf_path
        self._update_title()
        if self.project_title != previous_title:
            self.truck_page.preview_attempted = False
            self.truck_page.show_report()
        self.statusBar().showMessage(f"Проект сохранён: {output}")

    @property
    def export_project_name(self):
        return self.project_file.stem if self.project_file else self.project.name

    @property
    def project_title(self):
        name = self.project.name.strip() or "Новый проект"
        if self.project_file is None:
            return name
        title = self.export_project_name
        return title if name in ("Новый проект", title) else f"{title} ({name})"

    @property
    def report_project(self):
        # Keep the saved project and individual order rows unchanged.
        return replace(self.project, name=self.project_title)

    def _update_title(self):
        title = self.project_title
        if self.project_file is None:
            title += " (не сохранён)"
        tab = self.tabs.tabText(self.tabs.currentIndex())
        self.setWindowTitle(f"{title} — {tab} — Palletization Lab")


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Palletization Lab")
    icons = Path(__file__).resolve().parent / "resources" / "icons"
    app.setWindowIcon(QIcon(str(icons / "pallet.ico")))
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLE)
    if sys.argv[1:] == ["--check-runtime"]:
        from visualization.render_check import check_production_documents
        import pyvista
        from pyvistaqt import QtInteractor
        from PySide6.QtGui import QPixmap

        check_production_documents()
        if (not QtInteractor or pyvista.Box().n_cells != 6
                or any(app.windowIcon().pixmap(size, size).isNull() for size in (16, 32, 256))
                or any(QPixmap(str(icons / name)).isNull()
                       for name in ("spin_up.png", "spin_down.png"))):
            sys.exit(1)
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--check-rendering":
        from contextlib import nullcontext
        import os
        from traceback import format_exc

        from visualization.render_check import check_pallet_rendering

        with Path(sys.argv[2]).open("w", encoding="utf-8") as log:
            try:
                mesa_bin = os.environ.get("PALLETIZATIONLAB_TEST_MESA_BIN")
                dll_directory = (os.add_dll_directory(mesa_bin)
                                 if os.name == "nt" and mesa_bin else nullcontext())
                with dll_directory:
                    check_pallet_rendering(lambda line: print(line, file=log, flush=True))
            except Exception:
                log.write(format_exc())
                sys.exit(1)
        return
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
