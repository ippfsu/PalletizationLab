"""One PNG with a scaled truck floor and one full 3D view per loaded layout."""
import os
import sys
from collections import Counter
from math import ceil

from PySide6.QtCore import QRectF, Qt, QSaveFile, QIODevice
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen

from visualization.pallet_scene import mixed_color
from visualization.viewport import draw_pallet_scene
from reports.data import group_pallets


def render_pallet(plotter, scene):
    # Older X-only VTK builds abort the process instead of raising an exception.
    if sys.platform.startswith("linux") and not os.getenv("DISPLAY"):
        if plotter.render_window.IsA("vtkXOpenGLRenderWindow"):
            raise RuntimeError("Для 3D нужен X-сервер или VTK с поддержкой EGL/OSMesa.")
    drawn = draw_pallet_scene(plotter, scene)
    plotter.hide_axes()
    if drawn.caption is not None:
        drawn.caption.SetVisibility(False)
    plotter.set_background("white")
    plotter.enable_parallel_projection()
    plotter.reset_camera()
    plotter.render()
    pixels = plotter.screenshot(transparent_background=False)
    return QImage(pixels.tobytes(), pixels.shape[1], pixels.shape[0],
                  pixels.shape[1]*3, QImage.Format_RGB888).copy()


def compose_report(name, dimensions, result, labels, loads, picture, *, gap_mm=0, warning="", pallet_rect=None, sheet=None):
    length, width, height = dimensions
    count = len(loads)
    if not count:
        raise ValueError("Нет загруженных паллет.")
    columns = min(3, count)
    rows = ceil(count/columns)
    page_width = 2100
    margin = 72
    span = page_width-2*margin
    scale = min(span/length, 740/width)
    floor_width, floor_height = length*scale, width*scale
    x0, y0 = (page_width-floor_width)/2, 184 + (48 if warning else 0)
    start = int(y0+floor_height)+136
    tile_width = min(900, (span-24*(columns-1))//columns)
    tile_height = 556 if count <= 2 else 482
    image = QImage(page_width, start+rows*(tile_height+26)+40, QImage.Format_RGB32)
    if image.isNull():
        raise MemoryError("Недостаточно памяти для изображения.")
    image.fill(QColor("white"))
    painter = QPainter(image)
    ink = "#20344a"
    muted = "#4a6478"

    def text(rect, value, size, bold=False, color=ink, align=Qt.AlignLeft):
        font = QFont("Segoe UI")
        font.setPixelSize(size)
        font.setBold(bold)
        painter.setFont(font)
        painter.setPen(QColor(color))
        label = painter.fontMetrics().elidedText(value, Qt.ElideRight, int(rect.width()))
        painter.drawText(rect, align | Qt.AlignVCenter, label)

    try:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        text(QRectF(margin, 36, span, 60), f"Загрузка автомобиля   /   {name}", 44, True)
        summary = (f"Кузов {length:g} × {width:g} × {height:g} мм       "
                   f"Паллет {len(labels)}       Коробок {result.boxes}       "
                   f"Занято на полу {result.fill_percent:.1f} %       Осталось паллет {result.remaining}")
        text(QRectF(margin, 104, span, 46), summary, 29, color=muted)
        if gap_mm:
            text(QRectF(margin, 147, span, 34), f"Расстояние между паллетами: {gap_mm:g} мм", 24, color=muted)
        if warning:
            text(QRectF(margin, 184, span, 42), warning, 22, True, "#922b19")
        floor = QRectF(x0, y0, floor_width, floor_height)
        painter.fillRect(floor, QColor("#edf2f6"))
        for pos, index in zip(result.placements, labels):
            rect = QRectF(x0+pos.x_mm*scale, y0+(width-pos.top)*scale,
                          pos.length_mm*scale, pos.width_mm*scale)
            if pallet_rect:
                pallet_rect(rect)
            painter.fillRect(rect, QColor(mixed_color(index)).lighter(126))
            painter.setPen(QPen(QColor("white"), 3))
            painter.drawRect(rect)
            size = int(min(38, rect.height()*0.43, rect.width()/(len(str(index+1))+1)))
            if size >= 7:
                text(rect, str(index+1), size, True, align=Qt.AlignCenter)
            painter.setPen(QPen(QColor(ink), 3))
            if pos.rotated:
                painter.drawLine(rect.topLeft(), rect.bottomLeft())
            else:
                painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        painter.setPen(QPen(QColor(ink), 3))
        painter.drawRect(floor)
        text(QRectF(margin, start-102, span, 44),
             "Цифра — тип укладки паллеты. Тёмная линия отмечает сторону длины.", 25, color=muted)
        counts = Counter(labels)
        for i, load in enumerate(loads):
            row, col = divmod(i, columns)
            n = min(columns, count-row*columns)
            left = (page_width-n*tile_width-(n-1)*24)/2 + col*(tile_width+24)
            top = start+row*(tile_height+26)
            rect = QRectF(left, top, tile_width, tile_height)
            painter.setPen(QPen(QColor("#d9e3ea"), 2))
            painter.drawRoundedRect(rect, 14, 14)
            badge = QRectF(left+20, top+17, 72, 50)
            painter.fillRect(badge, QColor(mixed_color(i)).lighter(126))
            text(badge, str(i+1), 28, True, align=Qt.AlignCenter)
            text(QRectF(left+112, top+17, tile_width-135, 50),
                 f"Паллет {counts[i]}   ·   Коробок на паллете {load.boxes}", 25, True)
            text(QRectF(left+20, top+76, tile_width-40, 35),
                 f"{load.length_mm:g} × {load.width_mm:g} × {load.height_mm:g} мм", 24, color=muted)
            thumb = picture(i)
            area = rect.adjusted(14, 116, -14, -14)
            target = QRectF(thumb.rect())
            target.setSize(target.size().scaled(area.size(), Qt.KeepAspectRatio))
            target.moveCenter(area.center())
            painter.drawImage(target, thumb)
    finally:
        painter.end()
    if sheet is not None:
        from reports.truck_overview import TruckOverview
        return TruckOverview(image, sheet, start, rows, tile_height+26)
    return image


def save_report(image, path):
    output = QSaveFile(str(path))
    if not output.open(QIODevice.WriteOnly) or not image.save(output, "PNG") or not output.commit():
        raise OSError(output.errorString() or "Не удалось записать PNG.")
