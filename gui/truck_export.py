"""Export the calculated truck without changing the displayed layer or camera."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

from optimization.box_order import shipment_types
from visualization.box_order import order_scene
from optimization.search_control import SearchControl, SearchStopped
from visualization.pallet_scene import mixed_scene
from visualization.truck_report import compose_report, group_pallets, render_pallet, save_report


def export_report(window, path, progress):
    import pyvista as pv

    truck = window.truck_page
    result = truck.result
    mixed = window.mixed_page if truck.mixed_source else None
    labels, sources = group_pallets(result, mixed.pallets if mixed else None, truck.order_loads)
    loads = [truck.order_loads[i] if truck.order_loads else truck.loaded_pallet for i in sources]
    if truck.box_order:
        labels, loads = shipment_types(truck.box_order, result)
        sources = list(range(len(loads)))
    dimensions = truck.length.value(), truck.width.value(), truck.height.value()
    progress.setRange(0, len(sources)+1)
    progress.setValue(0)
    plotter = pv.Plotter(off_screen=True, window_size=(900, 600))
    try:
        def picture(index):
            progress.setLabelText(f"Подготовка паллеты {index+1} из {len(sources)}")
            progress.setValue(index+1)
            if progress.wasCanceled():
                raise SearchStopped
            if mixed:
                scene = mixed_scene(mixed.snapshot, mixed.pallets[sources[index]], control=SearchControl())
            elif truck.box_order:
                scene = order_scene(window.box_scene, loads[index].boxes, truck.box_order)
            else:
                scene = window.pallet_page.viewport.full_scene
            return render_pallet(plotter, scene)

        image = compose_report(window.project.name, dimensions, result, labels, loads, picture,
                               gap_mm=truck.gap.value())
        if not progress.wasCanceled():
            save_report(image, path)
            window.statusBar().showMessage(f"Схема загрузки сохранена: {path}")
    finally:
        plotter.close()


def export_dialog(window):
    if not window.truck_page.result or not window.truck_page.result.placements:
        return
    dialog = QFileDialog(window, "Экспорт загрузки автомобиля", "", "Изображение PNG (*.png)")
    dialog.setAcceptMode(QFileDialog.AcceptSave)
    dialog.setDefaultSuffix("png")
    dialog.selectFile("Загрузка автомобиля.png")
    if not dialog.exec():
        return
    path = Path(dialog.selectedFiles()[0])
    if path.suffix.lower() != ".png":
        QMessageBox.warning(window, "Экспорт PNG", "Укажите имя файла с расширением .png.")
        return
    progress = QProgressDialog("Подготовка схемы кузова", "Отмена", 0, 0, window)
    progress.setWindowModality(Qt.WindowModal)
    progress.setMinimumDuration(0)
    try:
        export_report(window, path, progress)
    except SearchStopped:
        window.statusBar().showMessage("Экспорт отменён.")
    except Exception as exc:
        QMessageBox.warning(window, "Не удалось сохранить PNG", str(exc))
    finally:
        progress.close()
        progress.deleteLater()
