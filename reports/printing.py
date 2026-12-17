"""Print selected sheets with the original numbering of the complete set."""
from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainter
from PySide6.QtPrintSupport import QPrinter


def page_list(documents):
    pages = [(doc, index) for doc in documents for index in range(len(doc.pages))]
    if not pages:
        raise ValueError("Нет листов для печати.")
    return pages


def selected_numbers(printer, total, current):
    numbers = list(range(1, total+1))
    mode = printer.printRange()
    if mode == QPrinter.CurrentPage:
        numbers = [n for n in numbers if n == current]
    elif mode == QPrinter.PageRange:
        ranges = printer.pageRanges()
        if ranges.isEmpty():
            numbers = [n for n in numbers if printer.fromPage() <= n <= printer.toPage()]
        else:
            numbers = [n for n in numbers if ranges.contains(n)]
    elif mode != QPrinter.AllPages:
        raise ValueError("Выберите все листы, текущий лист или диапазон.")
    if not numbers:
        raise ValueError("В выбранном диапазоне нет листов.")
    if printer.pageOrder() == QPrinter.LastPageFirst:
        numbers.reverse()
    return numbers


def print_pages(printer, pages, current):
    total = len(pages)
    numbers = selected_numbers(printer, total, current)
    # Detect unprintable diagrams before starting a physical job, including
    # steps that have not yet been visited in the preview.
    for number in numbers:
        doc, index = pages[number-1]
        try:
            doc.image(index, dpi=72, numbering=(number, total))
        except ValueError as exc:
            raise ValueError(f"Лист {number} из {total}. {exc}") from exc

    printer.setFullPage(False)
    painter = QPainter()
    if not painter.begin(printer):
        raise OSError("Не удалось начать печать. Проверьте принтер.")
    try:
        for i, number in enumerate(numbers):
            if i and not printer.newPage():
                raise OSError("Не удалось перейти к следующему листу.")
            doc, index = pages[number-1]
            doc.paint(painter, index, QRectF(0, 0, printer.width(), printer.height()),
                      numbering=(number, total))
        if not painter.end() or printer.printerState() in (QPrinter.Error, QPrinter.Aborted):
            raise OSError("Задание печати прервано.")
    except Exception:
        if painter.isActive():
            printer.abort()
            painter.end()
        raise
    return len(numbers)
