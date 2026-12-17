"""Export the selected pallet independently of the visible VTK camera."""
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

from reports.data import single_pallet
from reports.pallet import pallet_card
from reports.layers import layer_documents
from storage.results import single_key
from visualization.truck_report import render_pallet, save_report


def selected_data(window):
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
    return data, copies


def selected_card(window):
    import pyvista as pv

    data, copies = selected_data(window)
    page = window.pallet_page
    scene = page.viewport.full_scene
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


def save_layers(window, parent, progress):
    data, copies = selected_data(window)
    documents = layer_documents(data, copies=copies, warning=window.card_warning)
    total = sum(len(doc.pages) for _, doc in documents)
    progress.setRange(0, total)
    progress.setValue(0)
    base = f"Паллета {data.number} — схемы слоёв"
    destination = parent / base
    suffix = 1
    while destination.exists():
        suffix += 1
        destination = parent / f"{base} ({suffix})"
    # Publish only a complete set. Never replace a previous export.
    with TemporaryDirectory(dir=parent) as tmp:
        folder = Path(tmp) / "sheets"
        folder.mkdir()
        number = 0
        for group, doc in documents:
            for index in range(len(doc.pages)):
                number += 1
                progress.setLabelText(f"Схема {group.code} · лист {number} из {total}")
                if progress.wasCanceled():
                    return None
                path = folder / f"{number:04d} — Схема {group.code}.png"
                save_report(doc.image(index, numbering=(number, total)), path)
                progress.setValue(number)
                if progress.wasCanceled():
                    return None
        folder.rename(destination)
    return destination


def layers_dialog(window):
    parent = QFileDialog.getExistingDirectory(window, "Папка для послойных схем")
    if not parent:
        return
    progress = QProgressDialog("Подготовка схем", "Отмена", 0, 0, window)
    progress.setWindowModality(Qt.WindowModal)
    progress.setAutoReset(False)
    progress.setMinimumDuration(0)
    try:
        path = save_layers(window, Path(parent), progress)
        window.statusBar().showMessage(f"Схемы сохранены: {path}" if path else "Экспорт отменён.")
    except Exception as exc:
        QMessageBox.warning(window, "Не удалось сохранить схемы", str(exc))
    finally:
        progress.close()
        progress.deleteLater()
