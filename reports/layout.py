"""Measure once, then paint each page on a full-sheet QPainter or QImage."""
from dataclasses import dataclass
from math import ceil, isfinite

from PySide6.QtCore import QMarginsF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QPageLayout, QPageSize, QPainter

from reports import styles

PAD = 16


@dataclass(frozen=True)
class Sheet:
    paper: str = "A4"
    orientation: str = "auto"


@dataclass(frozen=True)
class Row:
    cells: tuple[str, ...]
    height: int


@dataclass(frozen=True)
class Page:
    rows: tuple[Row, ...]
    figure_height: float


def _measure(text, width, font):
    metrics = QFontMetricsF(font)
    rect = QRectF(0, 0, width, 1000000)
    wrap = Qt.TextWordWrap
    bounds = metrics.boundingRect(rect, wrap, text)
    if bounds.width() > width + 1:
        wrap = Qt.TextWrapAnywhere
        bounds = metrics.boundingRect(rect, wrap, text)
    if bounds.width() > width + 1:
        raise ValueError("Слишком узкая колонка для текста.")
    return ceil(max(bounds.height(), metrics.height())) + 4, wrap


def _height(text, width, font):
    return _measure(text, width, font)[0]


class SheetDocument:
    """Common PDF layout and raster output for documents with a paint method."""

    def page_layout(self):
        """PDF and print targets use the same physical sheet and internal margins as PNG."""
        size = QPageSize.A4 if self.sheet.paper == "A4" else QPageSize.A3
        orientation = QPageLayout.Landscape if self.width > self.height else QPageLayout.Portrait
        return QPageLayout(QPageSize(size), orientation, QMarginsF(), QPageLayout.Millimeter)

    def image(self, index, dpi=300, *, numbering=None):
        if not 72 <= dpi <= 600:
            raise ValueError("Разрешение должно быть от 72 до 600 dpi.")
        image = QImage(round(self.width*dpi/254), round(self.height*dpi/254), QImage.Format_RGB32)
        if image.isNull():
            raise MemoryError("Недостаточно памяти для страницы.")
        image.fill(Qt.white)
        image.setDotsPerMeterX(round(dpi / 0.0254))
        image.setDotsPerMeterY(round(dpi / 0.0254))
        painter = QPainter(image)
        try:
            self.paint(painter, index, QRectF(image.rect()), numbering=numbering)
        finally:
            painter.end()
        return image


class Document(SheetDocument):
    """Optional first-page drawing followed by a table with repeating headers."""

    def __init__(self, title, project, columns, rows, *, paper="A4", orientation="auto",
                 figure=None, aspect=1.0, footer="Размеры в мм", min_figure=100, row_colors=None):
        if paper not in ("A4", "A3") or orientation not in ("auto", "portrait", "landscape"):
            raise ValueError("Недопустимый формат или ориентация листа.")
        if not isfinite(aspect) or aspect <= 0:
            raise ValueError("Некорректные пропорции изображения.")
        columns = tuple(columns)
        weights = [weight for _, weight in columns]
        if not weights or any(not isfinite(w) or w <= 0 for w in weights):
            raise ValueError("Укажите положительные ширины колонок.")
        self.title, self.project, self.footer = title, project, footer
        self.figure = figure
        self.row_colors = row_colors or {}
        self.title_font = styles.font(18, True)
        self.body_font = styles.font()
        self.head_font = styles.font(10, True)
        self.small_font = styles.font(9)
        short, long = (2100, 2970) if paper == "A4" else (2970, 4200)
        landscape = orientation == "landscape" or (
            orientation == "auto" and ((figure and aspect >= 1.6) or len(columns) > 6))
        self.width, self.height = (long, short) if landscape else (short, long)
        self.sheet = Sheet(paper, "landscape" if landscape else "portrait")
        self.span = self.width - 240
        total = sum(weights)
        self.widths = [self.span * w / total for w in weights]
        if min(self.widths) < 100:
            raise ValueError("Слишком узкая колонка. Выберите более широкий лист.")
        self.title_height = _height(title, self.span, self.title_font)
        self.project_height = _height(project, self.span, self.body_font)
        self.top = 200 + self.title_height + self.project_height
        self.footer_height = _height(footer, self.span - 420, self.small_font)
        self.bottom = self.height - 180 - self.footer_height
        self.header = self._row([label for label, _ in columns], self.head_font)
        space = self.bottom - self.top - self.header.height
        if space < 100:
            raise ValueError("Заголовок и подписи не оставляют места для таблицы.")
        self.pages = []
        current = []
        figure_height = max(min_figure, min(self.span / aspect, space * 0.62)) if figure else 0
        available = space
        for values in rows:
            row = self._row(values, self.body_font)
            if row.height > space:
                raise ValueError("Строка не помещается на странице. Выберите другой формат листа.")
            if not current and figure_height:
                if space - row.height - 40 < min_figure:
                    if space < min_figure:
                        raise ValueError("Недостаточно места для схемы. Сократите заголовок.")
                    self.pages.append(Page((), space))
                    figure_height = 0
                else:
                    figure_height = min(figure_height, space - row.height - 40)
                    available -= figure_height + 40
            if row.height > available:
                self.pages.append(Page(tuple(current), figure_height))
                current, figure_height, available = [], 0, space
            current.append(row)
            available -= row.height
        # A short table leaves space for a larger drawing without changing pagination.
        if figure_height and current:
            figure_height = min(self.span / aspect, figure_height + available)
        self.pages.append(Page(tuple(current), figure_height))

    def _row(self, values, font):
        cells = tuple(map(str, values))
        if len(cells) != len(self.widths):
            raise ValueError("Количество ячеек не совпадает с числом колонок.")
        height = max(_height(s, w - 2*PAD, font) for s, w in zip(cells, self.widths))
        return Row(cells, height + 2*PAD)

    def paint(self, painter, index, target, *, numbering=None):
        page = self.pages[index]
        number, total = numbering or (index+1, len(self.pages))
        painter.save()
        try:
            scale = min(target.width()/self.width, target.height()/self.height)
            painter.translate(target.center().x() - self.width*scale/2,
                              target.center().y() - self.height*scale/2)
            painter.scale(scale, scale)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.fillRect(QRectF(0, 0, self.width, self.height), QColor("white"))

            def text(rect, value, font, color, align=Qt.AlignLeft):
                painter.setPen(QColor(color))
                painter.setFont(font)
                painter.drawText(rect, int(align | Qt.AlignVCenter) | int(_measure(value, rect.width(), font)[1]), value)

            painter.fillRect(QRectF(120, 110, self.span, 9), QColor(styles.ACCENT))
            text(QRectF(120, 143, self.span, self.title_height), self.title, self.title_font, styles.INK)
            text(QRectF(120, 155+self.title_height, self.span, self.project_height),
                 self.project, self.body_font, styles.MUTED)
            y = self.top
            if page.figure_height:
                rect = QRectF(120, y, self.span, page.figure_height)
                painter.save()
                try:
                    painter.setClipRect(rect, Qt.IntersectClip)
                    self.figure(painter, rect)
                finally:
                    painter.restore()
                y += page.figure_height + 40
            for n, row in enumerate((self.header, *page.rows) if page.rows else ()):
                background = styles.HEADER if not n else styles.STRIPE if n % 2 == 0 else "white"
                painter.fillRect(QRectF(120, y, self.span, row.height), QColor(background))
                if n and row.cells[0] in self.row_colors:
                    painter.fillRect(QRectF(120, y, self.widths[0], row.height), self.row_colors[row.cells[0]])
                x = 120
                for cell, w in zip(row.cells, self.widths):
                    text(QRectF(x+PAD, y+PAD, w-2*PAD, row.height-2*PAD),
                         cell, self.body_font if n else self.head_font, styles.INK)
                    x += w
                y += row.height
                painter.fillRect(QRectF(120, y-2, self.span, 2), QColor(styles.RULE))
            painter.fillRect(QRectF(120, self.bottom+25, self.span, 3), QColor(styles.ACCENT))
            text(QRectF(120, self.bottom+50, self.span-420, self.footer_height),
                 self.footer, self.small_font, styles.MUTED)
            text(QRectF(self.width-520, self.bottom+50, 400, self.footer_height),
                 f"Лист {number} из {total}", self.small_font, styles.INK, Qt.AlignRight)
        finally:
            painter.restore()
