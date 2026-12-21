"""Export the calculated truck without changing the displayed layer or camera."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

from reports.data import truck_data
from gui.support_confirmation import confirm_release, truck_warning
from reports.names import export_name
from visualization.box_order import order_scene
from optimization.search_control import SearchControl, SearchStopped
from visualization.pallet_scene import mixed_scene
from visualization.truck_report import compose_report, render_pallet, save_report


def selected_truck(window):
    truck = window.truck_page
    result = truck.result
    mixed = window.mixed_page if truck.mixed_source else None
    dimensions = truck.length.value(), truck.width.value(), truck.height.value()
    return truck_data(window.project_title, dimensions, truck.gap.value(), result,
                      pallet=truck.loaded_pallet, pallets=mixed.pallets if mixed else None,
                      loads=truck.order_loads, order=truck.box_order)


def production_card(window):
    from reports.truck import truck_card

    truck = window.truck_page
    return truck_card(selected_truck(window), order=truck.box_order, order_loads=truck.order_loads,
                      mixed=truck.mixed_source, sheet=window.sheet, warning=truck_warning(window))


def card_dialog(window):
    if not confirm_release(window, "truck"):
        return
    from gui.pallet_export import _sets_dialog, _save_set

    def save(window, parent, progress):
        doc = production_card(window)
        return _save_set(parent, window.export_project_name, "Загрузка автомобиля", [(doc.title, doc)], progress)

    _sets_dialog(window, "Папка для карты загрузки автомобиля", save)


def truck_overview(window, update=None, *, project=None, pallet_rect=None, sheet=None):
    """Build the same overview for the workspace and both PNG export paths."""
    import pyvista as pv

    truck = window.truck_page
    mixed = window.mixed_page if truck.mixed_source else None
    report = selected_truck(window)
    sources, loads = report.sources, report.loads
    warning = truck_warning(window)
    plotter = pv.Plotter(off_screen=True, window_size=(900, 600))
    try:
        def picture(index):
            if update:
                update(index, len(sources))
            if mixed:
                scene = mixed_scene(mixed.snapshot, mixed.pallets[sources[index]], control=SearchControl())
            elif truck.box_order:
                scene = order_scene(window.box_scene, loads[index].boxes, truck.box_order)
            else:
                scene = window.pallet_page.viewport.full_scene
            return render_pallet(plotter, scene)

        return compose_report(project or report.project, report.dimensions_mm, report.layout,
                              report.labels, loads, picture, gap_mm=report.gap_mm,
                              warning=warning, pallet_rect=pallet_rect, sheet=sheet)
    finally:
        plotter.close()


def export_report(window, path, progress):
    def update(index, count):
        progress.setRange(0, count+1)
        progress.setLabelText(f"Подготовка паллеты {index+1} из {count}")
        progress.setValue(index+1)
        if progress.wasCanceled():
            raise SearchStopped

    image = truck_overview(window, update)
    if not progress.wasCanceled():
        save_report(image, path)
        window.statusBar().showMessage(f"Схема загрузки сохранена: {path}")


def export_dialog(window):
    if not window.truck_page.result or not window.truck_page.result.placements:
        return
    if not confirm_release(window, "truck"):
        return
    dialog = QFileDialog(window, "Экспорт загрузки автомобиля", "", "Изображение PNG (*.png)")
    dialog.setAcceptMode(QFileDialog.AcceptSave)
    dialog.setDefaultSuffix("png")
    dialog.selectFile(export_name(window.export_project_name, "Загрузка автомобиля") + ".png")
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
