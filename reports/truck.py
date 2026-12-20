"""Printable truck floor and manifest for an already calculated shipment."""
from collections import Counter, defaultdict
from datetime import date

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPen

from reports import styles
from reports.dimensions import mm
from reports.layout import Document, Sheet
from visualization.pallet_scene import mixed_color


def floor_rectangles(data, frame):
    length, width, _ = data.dimensions_mm
    scale = min(frame.width()/length, frame.height()/width)
    floor = QRectF(0, 0, length*scale, width*scale)
    floor.moveCenter(frame.center())
    slots = [QRectF(floor.left()+p.x_mm*scale, floor.bottom()-p.top*scale,
                    p.length_mm*scale, p.width_mm*scale) for p in data.layout.placements]
    return floor, slots


def _color(index):
    return QColor(mixed_color(index)).lighter(130)


def _plan(data):
    def draw(painter, rect):
        floor, slots = floor_rectangles(data, rect.adjusted(6, 6, -6, -78))
        painter.fillRect(floor, QColor(styles.STRIPE))
        for pos, index, slot in zip(data.layout.placements, data.labels, slots):
            painter.fillRect(slot, _color(index))
            painter.setPen(QPen(QColor("white"), 3))
            painter.drawRect(slot)
            painter.setPen(QPen(QColor(styles.INK), 5))
            if pos.rotated:
                painter.drawLine(slot.topLeft(), slot.bottomLeft())
            else:
                painter.drawLine(slot.bottomLeft(), slot.bottomRight())
            label = str(index+1)
            for size in (14, 12, 10, 8, 7):
                painter.setFont(styles.font(size, True))
                metrics = painter.fontMetrics()
                if metrics.horizontalAdvance(label)+8 <= slot.width() and metrics.height()+8 <= slot.height():
                    painter.drawText(slot, Qt.AlignCenter, label)
                    break
            else:
                if len(data.loads) > 1:
                    raise ValueError("Номера типов не помещаются на плане. Выберите альбомный A3 или быстрый экспорт PNG.")
        painter.setPen(QPen(QColor(styles.INK), 3))
        painter.drawRect(floor)
        painter.setFont(styles.font(10, True))
        painter.setPen(QColor(styles.ACCENT))
        painter.drawText(QRectF(rect.left(), rect.bottom()-65, rect.width(), 60), Qt.AlignCenter,
                         "Кабина     ←     Условное направление загрузки     ←     Задние двери")
    return draw


def truck_card(data, *, order=None, order_loads=(), mixed=False, sheet=Sheet(), warning=""):
    layout = data.layout
    if not data.labels or len(data.labels) != len(layout.placements):
        raise ValueError("Проверьте расчёт загрузки автомобиля.")
    counts = Counter(data.labels)
    numbers = defaultdict(list)
    for index, number in zip(data.labels, layout.numbers):
        numbers[index].append(number)
    rows = []
    for i, load in enumerate(data.loads):
        size = " × ".join(map(mm, (load.length_mm, load.width_mm, load.height_mm)))
        if order:
            kind = "Полная" if load.boxes == order.template.boxes else "Неполная"
        elif numbers[i]:
            kind = "Сборная № " + ", ".join(map(str, sorted(numbers[i])))
        else:
            kind = "Автоподбор" if mixed else "Одинаковые"
        # Split long lists without duplicating quantities on continuation rows.
        chunks = [kind]
        if len(numbers[i]) > 30:
            ids = sorted(numbers[i])
            chunks = ["Сборная № " + ", ".join(map(str, ids[j:j+30])) for j in range(0, len(ids), 30)]
        rows.append((i+1, chunks[0], size, counts[i], load.boxes, counts[i]*load.boxes))
        rows.extend((i+1, chunk, "", "", "", "") for chunk in chunks[1:])
    rows.append(("", "Итого", "", len(data.labels), "", layout.boxes))
    dimensions = " × ".join(map(mm, data.dimensions_mm))
    summary = (f"{data.project}\nКузов   {dimensions} мм     ·     Расстояние между паллетами   {mm(data.gap_mm)} мм"
               f"     ·     Занято на полу   {mm(layout.area_mm2/1e6)} м² ({mm(layout.fill_percent)} %)"
               f"\nЗагружено паллет   {len(data.labels)}     ·     Коробок   {layout.boxes}")
    if order and not order.quantity:
        summary += "     ·     Максимальное заполнение одной машины"
    else:
        remaining = data.remaining_boxes
        if order_loads:
            remaining = sum(load.boxes for load in order_loads)-layout.boxes
        elif remaining is None and len(data.loads) == 1:
            remaining = layout.remaining*data.loads[0].boxes
        summary += f"     ·     Осталось паллет   {layout.remaining}"
        if remaining is not None:
            summary += f"     ·     На оставшихся паллетах коробок   {remaining}"
    if layout.notice:
        summary += "\n" + layout.notice
    footer = (f"{date.today():%d.%m.%Y}   ·   Размеры в мм   ·   Число на плане — тип паллеты. "
              "Тёмная линия отмечает сторону длины. Габариты указаны с грузом до поворота.")
    if mixed:
        footer += "\nОстаток учитывает только сформированные паллеты. Высоты взяты из расчёта сборного груза."
    if warning:
        footer += "\nВнимание! " + warning
    return Document("Загрузка автомобиля", summary,
                    [("Тип", 1), ("Паллеты", 4), ("Д × Ш × В, мм", 4), ("Паллет", 1.7),
                     ("Коробок на паллете", 2.8), ("Всего коробок", 2.4)], rows,
                    paper=sheet.paper, orientation=sheet.orientation, figure=_plan(data), aspect=3.2,
                    min_figure=450, row_colors={str(i+1): _color(i) for i in counts}, footer=footer)
