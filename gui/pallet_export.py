"""Export the selected pallet independently of the visible VTK camera."""
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox

from reports.data import single_pallet
from reports.pallet import pallet_card
from storage.results import single_key
from visualization.truck_report import render_pallet, save_report


def selected_card(window):
    import pyvista as pv

    page = window.pallet_page
    project = window.project
    boxes = page.order_selector.currentData()
    scene = page.viewport.full_scene
    if (window.box_template is None or not boxes or scene is None or
            project.results.get("single_v1") != single_key(project)):
        raise ValueError("Параметры изменились. Пересчитайте паллету.")
    plan = window.box_plan
    last = boxes != plan.template.boxes
    copies = plan.quantity // plan.template.boxes if plan.quantity and not last else 1
    geometry = page.dxf_geometry if project.bundle.mode != "rectangular" else None
    data = single_pallet(project, window.card_variant, boxes=boxes,
                         number=plan.pallet_count if last else 1, geometry=geometry)
    if len(data.positions) != scene.bundle_count or len(data.levels) != scene.layers:
        raise ValueError("Состав карты расходится с 3D-видом. Пересчитайте паллету.")
    plotter = pv.Plotter(off_screen=True, window_size=(1200, 960))
    try:
        picture = render_pallet(plotter, scene)
    finally:
        plotter.close()
    return pallet_card(data, picture, layer=page.viewport.layer_selector.value() or 1,
                       copies=copies, warning=window.card_warning)


def export_dialog(window):
    name, _ = QFileDialog.getSaveFileName(window, "Карта укладки", "Карта укладки.png",
                                          "Изображение PNG (*.png)")
    if not name:
        return
    path = Path(name)
    if not path.suffix:
        path = path.with_suffix(".png")
    if path.suffix.lower() != ".png":
        QMessageBox.warning(window, "Карта укладки", "Выберите файл PNG.")
        return
    try:
        save_report(selected_card(window).image(0), path)
        window.statusBar().showMessage(f"Карта укладки сохранена: {path}")
    except Exception as exc:
        QMessageBox.warning(window, "Не удалось сохранить карту", str(exc))
