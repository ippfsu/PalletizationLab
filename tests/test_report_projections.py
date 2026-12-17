import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from models.project import BundleSettings, OrderItem, Project
from optimization.mixed import Placement
from optimization.rectangular import optimize_rectangular
from reports.data import mixed_pallets, single_pallet
from reports.layout import Document
from reports.projections import TopView
from tests.test_dxf_importer import save_dxf


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def profile(directory):
    def draw(m):
        m.add_lwpolyline([(10, 20), (410, 20), (410, 320), (310, 320),
                          (310, 220), (210, 220), (210, 320), (10, 320)], close=True)
        m.add_circle((110, 100), 40)
    return str(save_dxf(directory, draw))


def test_projection_reads_actual_dxf_dimensions_and_keeps_snapshot(tmp_path):
    project = Project(bundle=BundleSettings("dxf_bounds", 500, 500, dxf_source=profile(tmp_path)))
    variant = optimize_rectangular(pallet_length_mm=1200, pallet_width_mm=800, base_height_mm=144,
                                   max_total_height_mm=944, bundle_length_mm=400,
                                   bundle_width_mm=300, bundle_height_mm=200, boxes_per_bundle=20)[0]
    data = single_pallet(project, variant)
    assert (data.parts[0].length_mm, data.parts[0].width_mm) == (400, 300)
    project.bundle.dxf_source = None
    with pytest.raises(ValueError, match="Нет контура"):
        single_pallet(project, variant)
    view = TopView(data)
    assert len(view.layers[144]) == variant.bundles_per_layer
    assert len(view.paths) <= 2
    doc = Document("Схема", data.project, [("Пачек", 1)], [[variant.bundles_per_layer]],
                   figure=view.figure(144), aspect=view.aspect)
    assert not doc.image(0, 100).isNull()


@pytest.mark.parametrize("flipped", [False, True])
def test_dxf_hole_and_open_cut_at_each_angle(tmp_path, flipped):
    bundle = BundleSettings("polygonal", 400, 300, dxf_source=profile(tmp_path))
    project = Project(order=[OrderItem("Вставка", 4, bundle)])
    pallet = [Placement(0, 0, 0, 144+200*i, bool(i%2), i >= 2, flipped) for i in range(4)]
    data = next(mixed_pallets(project, [pallet]))
    view = TopView(data)
    for i, z in enumerate(data.levels):
        pos, path = view.layers[z][0]
        assert pos.angle == 90*i
        for x, y, material in [(100, 80, False), (250, 260, False), (350, 60, True)]:
            if flipped:
                y = 300-y
            w, h = 400, 300
            for _ in range(i):
                x, y, w, h = h-y, x, h, w
            assert path.contains(QPointF(x, -y)) == material
    bundle.box_width_mm = 301
    with pytest.raises(ValueError, match="габариты"):
        next(mixed_pallets(project, [pallet]))


def test_overhang_and_sparse_level_keep_frame():
    project = Project(order=[OrderItem("Короб", 2, BundleSettings())])
    positions = [Placement(0, -20.5, 550, 144, False), Placement(0, 800, 0, 344, True)]
    view = TopView(next(mixed_pallets(project, [positions])))
    assert view.bounds == QRectF(-20.5, -850, 1220.5, 850)
    image = QImage(1250, 950, QImage.Format_RGB32)
    image.fill(Qt.white)
    frame = QRectF(image.rect())
    transform = view.transform(frame)
    painter = QPainter(image)
    try:
        view.figure(344)(painter, frame)
        assert painter.transform().isIdentity()
    finally:
        painter.end()
    def color(x, y):
        return image.pixelColor(transform.map(QPointF(x, -y)).toPoint())

    assert color(200, 200) == color(500, 650) != Qt.white
    assert color(900, 380) != color(200, 200)
    assert color(1150, 200) == color(200, 200)
    with pytest.raises(ValueError):
        view.figure(345)
