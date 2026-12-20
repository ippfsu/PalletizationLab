"""One release decision per operation, independent of the optimizer settings."""
from PySide6.QtWidgets import QMessageBox

from reports.data import mixed_pallets
from reports.steps import support_issue, support_warning
from storage.results import inputs


def issues(window, kind):
    if kind in ("truck", "truck_overview"):
        truck = window.truck_page
        if not truck.mixed_source:
            return []
        numbers = set(truck.result.numbers or [1])
    elif kind == "batch":
        numbers = None
    elif kind in ("mixed", "mixed_set", "steps"):
        numbers = {window.mixed_page.shown}
    else:
        return []

    page, project = window.mixed_page, window.project
    if page.blocked:
        raise ValueError(page.blocked)
    if not page.pallets or inputs(project, mixed=True) != page.input_key:
        raise ValueError("Исходные данные изменились. Пересчитайте сборный груз.")
    # Adjacent copies have identical geometry and actual box counts.
    result = []
    selected = next(iter(numbers)) if numbers and len(numbers) == 1 else None
    previous = issue = None
    for data in mixed_pallets(project, page.pallets, selected=selected):
        if numbers is not None and data.number not in numbers:
            continue
        signature = data.positions, data.boxes
        if previous != signature:
            try:
                issue = support_issue(data, project)
            except ValueError as exc:
                raise ValueError(f"Паллета № {data.number}. {exc}") from exc
            previous = signature
        if issue:
            result.append((data.number, *issue))
    return result


def truck_warning(window):
    problems = issues(window, "truck")
    if not problems:
        return ""
    number, percent, z = min(problems, key=lambda problem: problem[1])
    threshold = window.project.optimization.minimum_support_percent
    return f"Паллета № {number}. " + support_warning((percent, z), threshold)


def confirm_release(window, kind, *, preview=None):
    parent = preview or window
    try:
        problems = issues(window, kind)
    except Exception as exc:
        QMessageBox.warning(parent, "Выпуск документов невозможен", str(exc))
        return False
    if not problems:
        return True
    minimum = window.project.optimization.minimum_support_percent
    lines = [f"Паллета № {n} — {percent:.2f} % на высоте {z:g} мм" for n, percent, z in problems]
    box = QMessageBox(QMessageBox.Warning, "Недостаточная опора пачек",
                      f"Требуется не менее {minimum:g} %. Проверьте устойчивость груза.", parent=parent)
    info = "\n".join(lines[:8])
    if len(lines) > 8:
        info += f"\nВсего паллет с предупреждением — {len(lines)}. Полный список в подробностях."
        box.setDetailedText("\n".join(lines))
    box.setInformativeText(info)
    locate = box.addButton("Перейти к проблемному слою", QMessageBox.ActionRole)
    action = "Печатать" if preview else "Экспортировать"
    proceed = box.addButton(action + " с предупреждением", QMessageBox.AcceptRole)
    cancel = box.addButton("Отмена", QMessageBox.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    box.deleteLater()
    if clicked is locate:
        if preview:
            preview.reject()
        window.tabs.setCurrentWidget(window.mixed_page)
        number, _, z = problems[0]
        window.mixed_page.select(number, elevation=z)
    return clicked is proceed
