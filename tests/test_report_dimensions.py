import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from models.project import BundleSettings, OrderItem, Project
from optimization.mixed import Placement
from reports.data import mixed_pallets
from reports.dimensions import dimensioned_figure, measure, mm
from reports.layout import Document
from reports.projections import TopView
from tests.test_report_projections import profile


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def sample(limit=25):
    project = Project(order=[OrderItem("Короб", 2, BundleSettings("rectangular", 590, 395))])
    project.pallet.max_overhang_mm = limit
    positions = [Placement(0, -20.5, 35, 144, False), Placement(0, 575, 210, 344, True)]
    return TopView(next(mixed_pallets(project, [positions])))


def test_scope_and_signed_margins():
    view = sample()
    first, second = measure(view, 144), measure(view, 344)
    assert first.margins == (-20.5, 630.5, 35, 370)
    assert second.margins == (575, 230, 210, 0)
    assert second.side(3) == "по краю"
    assert first.side(0) == "свес 20,5"
    assert first.side(1) == "отступ 630,5"
    assert measure(view).margins == (-20.5, 230, 35, 0)
    assert measure(view).cargo.width() == 990.5
    assert first.base_height == 144 and first.total_height == 544
    assert "до 25 мм" in first.requirement
    assert "не менее 20 мм" in measure(sample(-20)).requirement
    assert "не допускается" in measure(sample(0)).requirement
    with pytest.raises(ValueError):
        measure(view, 999)


def test_dxf_fractional_clearance(tmp_path):
    b = BundleSettings("polygonal", 400, 300, dxf_source=profile(tmp_path))
    project = Project(order=[OrderItem("Вставка", 1, b)])
    project.pallet.max_overhang_mm = -20
    view = TopView(next(mixed_pallets(project, [[Placement(0, 19.999, 40, 144, True, True, True)]])))
    dims = measure(view)
    assert dims.side(0) == "отступ 19,999"
    assert dims.cargo.width() == pytest.approx(300)
    assert dims.cargo.height() == pytest.approx(400)
    assert dims.margins[3] == pytest.approx(360)
    assert [mm(v) for v in (1200, 933.25, 807.5, 0.0004, -1e-10)] == [
        "1200", "933,25", "807,5", "0,0004", "0"]


@pytest.mark.parametrize("paper", ["A4", "A3"])
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_dimensioned_sheet(paper, orientation):
    view = sample()
    before = QRectF(view.bounds)
    doc = Document("Карта", "Проект", [("Позиция", 1)], [[1]], paper=paper,
                   orientation=orientation, figure=dimensioned_figure(view, 344), aspect=view.aspect)
    page = doc.pages[0]
    available = doc.bottom - doc.top - doc.header.height - page.rows[0].height - 40
    assert page.figure_height == pytest.approx(min(doc.span / view.aspect, available))
    image = doc.image(0, 100)
    assert not image.isNull() and view.bounds == before
    target = QImage(100, 100, QImage.Format_RGB32)
    painter = QPainter(target)
    try:
        with pytest.raises(ValueError, match="места"):
            doc.figure(painter, QRectF(target.rect()))
        assert painter.transform().isIdentity()
    finally:
        painter.end()
