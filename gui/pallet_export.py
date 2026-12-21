"""Export the selected pallet independently of the visible VTK camera."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

from models.kits import incomplete, requirements
from reports.data import single_pallet, mixed_pallets
from reports.mixed import mixed_card
from reports.steps import support_issue, support_warning
from gui.support_confirmation import confirm_release
from reports.names import export_name
from reports.pallet import pallet_card
from reports.layers import layer_documents
from storage.results import inputs, single_key
from visualization.truck_report import render_pallet, save_report


def selected_data(window):
    page = window.pallet_page
    project = window.project
    boxes = page.order_selector.currentData()
    scene = page.viewport.full_scene
    if (window.box_template is None or not boxes or scene is None or
            project.results.get("single_v1") != single_key(project)):
        raise ValueError("Параметры изменились. Пересчитайте паллету.")
    return order_data(window, boxes, scene)


def order_data(window, boxes, scene):
    page, project = window.pallet_page, window.project
    plan = window.box_plan
    last = boxes != plan.template.boxes
    copies = plan.quantity // plan.template.boxes if plan.quantity and not last else 1
    geometry = page.dxf_geometry if project.bundle.mode != "rectangular" else None
    data = single_pallet(window.report_project, window.card_variant, boxes=boxes,
                         number=plan.pallet_count if last else 1, geometry=geometry)
    if len(data.positions) != scene.bundle_count or len(data.levels) != scene.layers:
        raise ValueError("Состав карты расходится с 3D-видом. Пересчитайте паллету.")
    return data, copies


def selected_card(window):
    data, copies = selected_data(window)
    page = window.pallet_page
    scene = page.viewport.full_scene
    picture = _picture(scene)
    return pallet_card(data, picture, layer=page.viewport.layer_selector.value() or 1,
                       copies=copies, warning=window.card_warning, sheet=window.sheet)


def _picture(scene):
    import pyvista as pv

    plotter = pv.Plotter(off_screen=True, window_size=(1200, 960))
    try:
        return render_pallet(plotter, scene)
    finally:
        plotter.close()


def selected_mixed_data(page):
    if page.blocked:
        raise ValueError(page.blocked)
    project = page.window.project
    scene = page.view.full_scene
    if not page.pallets or scene is None or inputs(project, mixed=True) != page.input_key:
        raise ValueError("Исходные данные изменились. Пересчитайте сборный груз.")
    number = page.shown
    data = next(mixed_pallets(page.window.report_project, page.pallets, selected=number))
    check_mixed(page, data, scene)
    return data


def check_mixed(page, data, scene):
    number = data.number
    if (data.boxes != page.loads[number-1].boxes or len(data.positions) != scene.bundle_count
            or abs(data.height_mm - page.loads[number-1].height_mm) > 1e-7
            or data.levels != scene.elevations):
        raise ValueError("Состав не совпадает с расчётом. Пересчитайте сборный груз.")


def selected_mixed_card(page):
    data = selected_mixed_data(page)
    return mixed_document(page, data, _picture(page.view.full_scene), page.view.layer_selector.value() or 1)


def mixed_document(page, data, picture, level=1, copies=1):
    project = page.window.project
    number = data.number
    counts = Counter(p.item for p in data.positions)
    warnings = [f"Неполный комплект № {kit}." for kit in incomplete(requirements(project), counts)]
    issue = support_issue(data, project)
    threshold = project.optimization.minimum_support_percent
    if issue:
        warnings.append(support_warning(issue, threshold))
    return mixed_card(data, picture, level=level, copies=copies,
                      group=project.order[data.parts[0].item].group, warning=" ".join(warnings),
                      sheet=page.window.sheet)


def export_dialog(window):
    default = export_name(window.export_project_name, "Карта укладки") + ".png"
    name, _ = QFileDialog.getSaveFileName(window, "Карта укладки", default,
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
    documents = layer_documents(data, copies=copies, warning=window.card_warning, sheet=window.sheet)
    return _save_set(parent, window.export_project_name, f"Послойные схемы - паллета {data.number}",
                     [(f"Схема {group.code}", doc) for group, doc in documents], progress)


def _save_set(parent, order, title, documents, progress):
    base = export_name(order, title)
    total = sum(len(doc.pages) for _, doc in documents)
    progress.setRange(0, total)
    progress.setValue(0)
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
        for label, doc in documents:
            for index in range(len(doc.pages)):
                number += 1
                progress.setLabelText(f"{label} · лист {number} из {total}")
                if progress.wasCanceled():
                    return None
                page = title
                if total > 1:
                    page += f" - {number:04d}" + (f" - {label}" if label != title else "")
                path = folder / (export_name(order, page) + ".png")
                save_report(doc.image(index, numbering=(number, total)), path)
                progress.setValue(number)
                if progress.wasCanceled():
                    return None
        folder.rename(destination)
    return destination


def layers_dialog(window):
    _sets_dialog(window, "Папка для послойных схем", save_layers)


def steps_dialog(page):
    if not confirm_release(page.window, "steps"):
        return
    from reports.steps import step_documents

    def save(window, parent, progress):
        data = selected_mixed_data(page)
        docs = step_documents(data, window.project, sheet=window.sheet)
        return _save_set(parent, window.export_project_name, f"Шаги укладки - паллета {data.number}", docs, progress)

    _sets_dialog(page.window, "Папка для шагов укладки", save)


def _sets_dialog(window, title, save):
    parent = QFileDialog.getExistingDirectory(window, title)
    if not parent:
        return
    progress = QProgressDialog("Подготовка схем", "Отмена", 0, 0, window)
    progress.setWindowModality(Qt.WindowModal)
    progress.setAutoReset(False)
    progress.setMinimumDuration(0)
    try:
        path = save(window, Path(parent), progress)
        window.statusBar().showMessage(f"Схемы сохранены: {path}" if path else "Экспорт отменён.")
    except Exception as exc:
        QMessageBox.warning(window, "Не удалось сохранить схемы", str(exc))
    finally:
        progress.close()
        progress.deleteLater()


def mixed_dialog(page):
    if not confirm_release(page.window, "mixed"):
        return
    window = page.window
    title = f"Карта сборной паллеты № {page.shown}"
    try:
        doc = selected_mixed_card(page)
        if len(doc.pages) == 1:
            default = export_name(window.export_project_name, title) + ".png"
            name, _ = QFileDialog.getSaveFileName(window, title, default, "Изображение PNG (*.png)")
            if not name:
                return
            path = Path(name)
            if not path.suffix:
                path = path.with_suffix(".png")
            if path.suffix.lower() != ".png":
                raise ValueError("Выберите файл PNG.")
            save_report(doc.image(0), path)
        else:
            parent = QFileDialog.getExistingDirectory(window, f"Папка для комплекта из {len(doc.pages)} листов")
            if not parent:
                return
            progress = QProgressDialog("Подготовка карты", "Отмена", 0, len(doc.pages), window)
            progress.setWindowModality(Qt.WindowModal)
            progress.setAutoReset(False)
            try:
                path = _save_set(Path(parent), window.export_project_name, title, [(title, doc)], progress)
            finally:
                progress.close()
                progress.deleteLater()
        window.statusBar().showMessage(f"Карта сохранена: {path}" if path else "Экспорт отменён.")
    except Exception as exc:
        QMessageBox.warning(window, "Не удалось сохранить карту сборной паллеты", str(exc))
