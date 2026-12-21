"""Export a calculated order one pallet group at a time."""
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QLabel, QLineEdit, QMessageBox, QProgressDialog)

from gui.pallet_export import check_mixed, mixed_document, order_data
from gui.truck_export import selected_truck, truck_overview
from gui.support_confirmation import confirm_release, truck_warning
from optimization.search_control import SearchControl, SearchStopped
from reports.data import mixed_pallets
from reports.layers import layer_documents
from reports.pallet import pallet_card
from reports.pdf import save_pdf
from reports.names import export_name, order_name
from reports.steps import step_documents
from reports.truck import truck_card
from storage.results import inputs, single_key
from visualization.box_order import order_scene
from visualization.pallet_scene import mixed_scene
from visualization.truck_report import render_pallet, save_report


@dataclass(frozen=True)
class Options:
    mixed: bool
    details: bool = False
    truck: bool = False
    pdf: bool = True
    png: bool = False
    order: str = ""
    note: str = ""
    overview: bool = False

    def caption(self, project):
        if self.order:
            project += f"   ·   Заказ № {self.order}"
        return project + ("\n" + self.note if self.note else "")


def truck_available(window, mixed):
    truck = window.truck_page
    return truck.export_card.isEnabled() and truck.mixed_source == mixed


def groups(window, options):
    project = window.project
    if options.mixed:
        page = window.mixed_page
        if page.blocked:
            raise ValueError(page.blocked)
        if not page.pallets or inputs(project, mixed=True) != page.input_key:
            raise ValueError("Пересчитайте сборный груз.")
        # The selector groups only adjacent identical placements with equal box counts.
        ends = dict(page.ranges.itemData(i) for i in range(page.ranges.count()))
        for data in mixed_pallets(window.report_project, page.pallets):
            start = data.number
            if start not in ends:
                continue
            scene = mixed_scene(page.snapshot, page.pallets[start-1], control=SearchControl())
            check_mixed(page, data, scene)
            yield data, scene, ends[start]-start+1
    else:
        if window.box_template is None or project.results.get("single_v1") != single_key(project):
            raise ValueError("Пересчитайте паллету.")
        plan = window.box_plan
        full, last = divmod(plan.quantity, plan.template.boxes) if plan.quantity else (1, 0)
        for boxes in (plan.template.boxes if full else 0, last):
            if boxes:
                scene = order_scene(window.box_scene, boxes, plan)
                data, copies = order_data(window, boxes, scene)
                yield data, scene, copies


def packet(window, options, data, picture, copies):
    caption = options.caption(data.project)
    if options.mixed and copies > 1:
        caption += "\nСостав указан на одну паллету"
    data = replace(data, project=caption)
    if options.mixed:
        yield mixed_document(window.mixed_page, data, picture, copies=copies)
        if options.details:
            for _, doc in step_documents(data, window.project, copies=copies, sheet=window.sheet):
                yield doc
    else:
        yield pallet_card(data, picture, copies=copies, warning=window.card_warning, sheet=window.sheet)
        if options.details:
            for _, doc in layer_documents(data, copies=copies, warning=window.card_warning, sheet=window.sheet):
                yield doc


def save_batch(window, parent, options, update):
    import pyvista as pv

    if not options.pdf and not options.png:
        raise ValueError("Выберите формат экспорта.")
    if (options.truck or options.overview) and not truck_available(window, options.mixed):
        raise ValueError("Загрузка автомобиля не соответствует выбранному расчёту.")

    def check(message):
        if not update(message):
            raise SearchStopped

    def write(label, docs, *, vehicle=False, pdf_only=False):
        docs = tuple(docs)
        total = sum(len(doc.pages) for doc in docs)
        card = "Карта сборной паллеты" if options.mixed else "Карта укладки"
        if vehicle:
            title = label
        elif options.details:
            title = ("Карта и шаги укладки" if options.mixed else "Карта и послойные схемы") + " - " + label
        else:
            title = card + " - " + label
        if options.pdf:
            def progress(done, count):
                check(f"{label} · PDF · {done} из {count}")
                return True
            save_pdf(folder / (export_name(base, title) + ".pdf"), docs, progress)
        if options.png and not pdf_only:
            number = 0
            for position, doc in enumerate(docs):
                for index in range(len(doc.pages)):
                    number += 1
                    check(f"{label} · PNG · {number} из {total}")
                    page = title
                    if total > 1:
                        if options.details and not vehicle:
                            part = doc.title.split("/")[0].strip() if position else card
                            page = f"{label} - {number:04d} - {part}"
                        else:
                            page += f" - {number:04d}"
                    save_report(doc.image(index, numbering=(number, total)),
                                folder / (export_name(base, page) + ".png"))

    base = order_name(window.export_project_name)
    label = None
    with TemporaryDirectory(dir=parent) as tmp:
        folder = Path(tmp) / "reports"
        folder.mkdir()
        plotter = pv.Plotter(off_screen=True, window_size=(1200, 960))
        try:
            for data, scene, copies in groups(window, options):
                start, end = data.number, data.number+copies-1
                label = f"Паллета {start:04d}" if start == end else f"Паллеты {start:04d}–{end:04d}"
                check(label)
                picture = render_pallet(plotter, scene)
                write(label, packet(window, options, data, picture, copies))
            if label is None:
                raise ValueError("Нет рассчитанных паллет.")
            if options.truck:
                label = "Загрузка автомобиля"
                truck = window.truck_page
                snapshot = selected_truck(window)
                snapshot = replace(snapshot, project=options.caption(snapshot.project))
                write(label, [truck_card(snapshot, order=truck.box_order, order_loads=truck.order_loads,
                                         mixed=options.mixed, sheet=window.sheet, warning=truck_warning(window))], vehicle=True)
            if options.overview:
                label = "Схема загрузки автомобиля с 3D-видами"
                doc = truck_overview(window, lambda i, n: check(f"{label} · {i+1} из {n}"),
                                     project=options.caption(window.project_title).replace("\n", " · "),
                                     sheet=window.sheet)
                if options.pdf:
                    write(label, [doc], vehicle=True, pdf_only=True)
                if options.png:
                    save_report(doc.overview, folder / (export_name(base, label) + ".png"))
            check("Завершение экспорта")
        except ValueError as exc:
            raise ValueError(f"{label or base}. {exc}") from exc
        finally:
            plotter.close()
        target = parent / base
        suffix = 1
        while target.exists():
            suffix += 1
            target = parent / f"{base} ({suffix})"
        folder.rename(target)
        return target


def batch_dialog(window):
    dialog = QDialog(window)
    dialog.setWindowTitle("Пакетный экспорт")
    form = QFormLayout(dialog)
    source = QComboBox()
    for title, mixed, page in (("Паллетизация", False, window.pallet_page),
                               ("Сборный груз", True, window.mixed_page)):
        if page.export_card.isEnabled():
            source.addItem(title, mixed)
    if not source.count():
        dialog.deleteLater()
        QMessageBox.information(window, "Пакетный экспорт",
                                window.mixed_page.blocked or "Сначала рассчитайте паллеты.")
        return
    form.addRow("Расчёт", source)
    form.addRow(QLabel("Все рассчитанные паллеты. Одинаковые подряд объединяются.\n"
                       "На карте показан нижний уровень."))
    details = QCheckBox("Добавить послойные схемы или шаги укладки")
    truck = QCheckBox("Добавить карту загрузки автомобиля")

    overview = QCheckBox("Добавить схему загрузки с 3D-видами")

    def refresh():
        overview.setChecked(False)
        truck.setChecked(False)
        available = truck_available(window, source.currentData())
        for option in (truck, overview):
            option.setEnabled(available)
            option.setToolTip("" if available else "Рассчитайте загрузку автомобиля для выбранного расчёта.")

    source.currentIndexChanged.connect(refresh)
    refresh()
    form.addRow(details)
    form.addRow(truck)
    formats = QComboBox()
    formats.addItems(["PDF", "PNG", "PDF и PNG"])
    form.addRow("Формат", formats)
    form.addRow(overview)
    order, note = QLineEdit(), QLineEdit()
    form.addRow("Номер заказа", order)
    form.addRow("Примечание", note)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText("Выбрать папку…")
    buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    try:
        if not dialog.exec():
            return
        options = Options(source.currentData(), details.isChecked(), truck.isChecked(),
                          formats.currentIndex() != 1, formats.currentIndex() != 0,
                          order.text().strip(), note.text().strip(), overview.isChecked())
    finally:
        dialog.deleteLater()
    if options.mixed and not confirm_release(window, "batch"):
        return
    parent = QFileDialog.getExistingDirectory(window, "Папка для комплекта документов")
    if not parent:
        return
    progress = QProgressDialog("Подготовка карт", "Отмена", 0, 0, window)
    progress.setWindowModality(Qt.WindowModal)

    def update(message):
        from PySide6.QtWidgets import QApplication
        progress.setLabelText(message)
        QApplication.processEvents()
        return not progress.wasCanceled()

    try:
        progress.show()
        path = save_batch(window, Path(parent), options, update)
        window.statusBar().showMessage(f"Документы сохранены: {path}")
    except SearchStopped:
        window.statusBar().showMessage("Экспорт отменён.")
    except Exception as exc:
        QMessageBox.warning(window, "Не удалось сохранить комплект", str(exc))
    finally:
        progress.close()
        progress.deleteLater()
