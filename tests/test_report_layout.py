import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFontMetricsF, QImage, QPainter
from PySide6.QtWidgets import QApplication

from reports.layout import Document, _measure
from reports.styles import font


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def sheet(**options):
    return Document("Состав паллеты", "Контрольный заказ", [("Позиция", 1), ("Изделие", 3)],
                    [(i, "Короб с усиленным дном " * 4) for i in range(75)], **options)


@pytest.mark.parametrize("paper,orientation,size", [
    ("A4", "portrait", (1240, 1754)), ("A4", "landscape", (1754, 1240)),
    ("A3", "portrait", (1754, 2480)), ("A3", "landscape", (2480, 1754)),
])
def test_sheet_dimensions_and_margins(paper, orientation, size):
    doc = sheet(paper=paper, orientation=orientation)
    image = doc.image(0, 150)
    assert (image.width(), image.height()) == size
    assert image.dotsPerMeterX() == image.dotsPerMeterY() == 5906
    assert image.pixelColor(0, 0) == Qt.white
    assert image.pixelColor(image.width()//2, round(114*150/254)) != Qt.white


def test_pagination_and_figure():
    calls = []

    def draw(painter, rect):
        calls.append(rect)
        painter.translate(100, 100)

    doc = sheet(figure=draw, aspect=2)
    assert doc.width > doc.height and len(doc.pages) > 1
    assert [int(r.cells[0]) for page in doc.pages for r in page.rows] == list(range(75))
    for page in doc.pages:
        used = sum(row.height for row in page.rows) + doc.header.height
        if page.figure_height:
            used += page.figure_height + 40
        assert doc.top + used <= doc.bottom + 1e-6
    target = QImage(800, 600, QImage.Format_RGB32)
    painter = QPainter(target)
    try:
        for index in range(len(doc.pages)):
            doc.paint(painter, index, QRectF(target.rect()))
            assert painter.transform().isIdentity()
    finally:
        painter.end()
    assert len(calls) == 1 and calls[0].top() == doc.top


def test_word_wrap_and_long_codes():
    face = font()
    words = "Короб с усиленным дном"
    metrics = QFontMetricsF(face)
    width = max(metrics.horizontalAdvance(word) for word in words.split()) + metrics.height()
    height, wrap = _measure(words, width, face)
    assert wrap == Qt.TextWordWrap
    assert height > metrics.height() + 5
    assert _measure("Я"*100, 250, font())[1] == Qt.TextWrapAnywhere
    with pytest.raises(ValueError, match="Строка"):
        Document("Карта", "Проект", [("Код", 1)], [["А"*10000]])
    with pytest.raises(ValueError, match="ячеек"):
        Document("Карта", "Проект", [("Код", 1)], [[1, 2]])
