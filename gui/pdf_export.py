"""Document menus for the current pallet, mixed pallet and vehicle."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

from gui.pallet_export import selected_card, selected_data, selected_mixed_card, selected_mixed_data
from gui.truck_export import production_card, truck_overview
from gui.support_confirmation import confirm_release
from reports.layers import layer_documents
from reports.pdf import save_pdf
from reports.names import export_name
from reports.steps import step_documents


def documents(window, kind):
    if kind == "truck_overview":
        yield truck_overview(window, sheet=window.sheet)
    elif kind == "truck":
        yield production_card(window)
    elif kind in ("single", "layers", "single_set"):
        if kind != "layers":
            yield selected_card(window)
        if kind != "single":
            data, copies = selected_data(window)
            for _, doc in layer_documents(data, copies=copies, warning=window.card_warning, sheet=window.sheet):
                yield doc
    elif kind in ("mixed", "steps", "mixed_set"):
        page = window.mixed_page
        if kind != "steps":
            yield selected_mixed_card(page)
        if kind != "mixed":
            for _, doc in step_documents(selected_mixed_data(page), window.project, sheet=window.sheet):
                yield doc
    else:
        raise ValueError("Неизвестный вид документа.")


def document_menu(window, file_menu, label, handler):
    menu = file_menu.addMenu(label)
    single, mixed = window.pallet_page, window.mixed_page
    entries = [
        ("single", "Карта укладки", single.export_card),
        ("layers", "Послойные схемы", single.export_layers),
        ("single_set", "Карта и послойные схемы", single.export_layers),
        ("mixed", "Карта сборной паллеты", mixed.export_card),
        ("steps", "Шаги укладки сборной паллеты", mixed.export_steps),
        ("mixed_set", "Карта и шаги укладки сборной паллеты", mixed.export_steps),
        ("truck", "Карта загрузки автомобиля", window.truck_page.export_card),
        ("truck_overview", "Схема загрузки автомобиля с 3D-видами", window.truck_page.export),
    ]
    actions = []
    for kind, title, button in entries:
        if kind in ("mixed", "truck"):
            menu.addSeparator()
        if handler is png_dialog and kind in ("truck", "truck_overview"):
            # These existing actions also control the vehicle preview.
            action = button
            menu.addAction(action)
        else:
            action = menu.addAction(title+"…")
            action.setEnabled(False)
            action.triggered.connect(lambda checked=False, k=kind, t=title: handler(window, k, t))
        action.setData(kind)
        actions.append((action, button, title))

    menu.setToolTipsVisible(True)

    def refresh():
        for action, button, title in actions:
            enabled = button.isEnabled()
            if action is not button:
                action.setEnabled(enabled)
            reason = detail = ""
            if not enabled:
                if action.data() in ("single", "layers", "single_set"):
                    reason = "Рассчитайте паллету"
                elif action.data() in ("mixed", "steps", "mixed_set"):
                    detail = mixed.blocked
                    reason = "Выпуск заблокирован" if detail else "Рассчитайте сборный груз"
                else:
                    truck = window.truck_page
                    if truck.result is not None and not truck.result.placements:
                        reason = "В кузове нет паллет"
                    elif truck.loaded_pallet is None:
                        reason = "Сначала рассчитайте паллеты"
                    else:
                        reason = "Рассчитайте загрузку автомобиля"
            action.setText(title + (" — " + reason if reason else "…"))
            action.setToolTip(detail or reason or title)

    menu.aboutToShow.connect(refresh)
    return menu


def png_dialog(window, kind, title):
    from gui.pallet_export import _save_set, _sets_dialog

    if kind == "single":
        window.export_card()
    elif kind == "layers":
        window.export_layers()
    elif kind == "mixed":
        window.mixed_page.export_selected()
    elif kind == "steps":
        window.mixed_page.export_sequence()
    elif kind in ("single_set", "mixed_set") and confirm_release(window, kind):
        if kind == "mixed_set":
            title += f" № {window.mixed_page.shown}"

        def save(window, parent, progress):
            sheets = [(doc.title.partition("/")[0].strip(), doc) for doc in documents(window, kind)]
            return _save_set(parent, window.export_project_name, title, sheets, progress)

        _sets_dialog(window, "Папка для комплекта PNG", save)


def export_dialog(window, kind, title):
    if not confirm_release(window, kind):
        return
    dialog = QFileDialog(window, "Экспорт PDF", "", "Документ PDF (*.pdf)")
    dialog.setAcceptMode(QFileDialog.AcceptSave)
    dialog.setDefaultSuffix("pdf")
    document = "Загрузка автомобиля" if kind == "truck" else title
    if kind in ("mixed", "mixed_set", "steps"):
        document += f" № {window.mixed_page.shown}"
    dialog.selectFile(export_name(window.export_project_name, document) + ".pdf")
    try:
        if not dialog.exec():
            return
        path = Path(dialog.selectedFiles()[0])
    finally:
        dialog.deleteLater()
    if path.suffix.lower() != ".pdf":
        QMessageBox.warning(window, "Экспорт PDF", "Укажите имя файла с расширением .pdf.")
        return
    progress = QProgressDialog("Подготовка PDF", "Отмена", 0, 0, window)
    progress.setWindowModality(Qt.WindowModal)
    progress.setAutoReset(False)
    progress.setMinimumDuration(0)

    def update(done, total):
        if not done:
            progress.setRange(0, total)
        progress.setLabelText(f"Записано листов   {done} из {total}")
        progress.setValue(done)
        return not progress.wasCanceled()

    try:
        progress.show()
        saved = save_pdf(path, documents(window, kind), update)
        window.statusBar().showMessage(f"PDF сохранён: {path}" if saved else "Экспорт отменён.")
    except Exception as exc:
        QMessageBox.warning(window, "Не удалось сохранить PDF", str(exc))
    finally:
        progress.close()
        progress.deleteLater()
