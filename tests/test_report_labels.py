from dataclasses import replace

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication
from shapely.geometry import Polygon, box

from models.manual_layer import ManualPlacement
from reports.labels import _fit, draw_marks, legend
from reports.layers import layer_documents
from reports.projections import TopView
from tests.test_report_layers import sample
from visualization.outline import outline_path


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def orientations():
    data = sample([[ManualPlacement(400*(i%4), 400*(i//4), bool(i%2), bool(i%4 >= 2), i>=4)
                    for i in range(8)]])
    return replace(data, base_mm=(1600, 800, 144))


def test_all_quarter_turns_with_and_without_flip():
    data = orientations()
    view = TopView(data)
    for i, (pos, path) in enumerate(view.layers[144]):
        mark = _fit(pos, path, 1, ())
        assert mark.arrow
        assert mark.lines == ("01", ("П " if i>=4 else "") + str(90*(i%4)) + "°")
        assert path.contains(mark.rect)
    assert "П —" in legend(view.layers[144])
    assert "П —" not in legend(view.layers[144][:4])
    (_, doc), = layer_documents(data)
    assert "П —" in doc.footer
    assert not doc.image(0, 100).isNull()


def test_mark_avoids_hole_and_keeps_three_digit_position():
    pos = replace(orientations().positions[0], item=100)
    shape = Polygon(box(0, 0, 800, 600).exterior, [box(300, 180, 500, 420).exterior])
    path = outline_path(shape)
    mark = _fit(pos, path, 1, ())
    assert mark.lines[0] == "101"
    assert path.contains(mark.rect) and not mark.rect.intersects(QRectF(300, -420, 200, 240))
    assert _fit(pos, path, 0.01, ()) is None


def test_tiny_profiles_are_not_overprinted():
    view = TopView(orientations())
    img = QImage(100, 100, QImage.Format_RGB32)
    img.fill(Qt.white)
    painter = QPainter(img)
    try:
        assert draw_marks(painter, view, 144, view.transform(QRectF(img.rect()))) == 8
        assert painter.transform().isIdentity()
    finally:
        painter.end()
    assert img.pixelColor(50, 50) == Qt.white
