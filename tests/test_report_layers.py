from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication
from shapely import box

from models.manual_layer import ManualLayer, ManualPlacement
from models.project import Project
from reports.data import single_pallet
from reports.layers import group_layers, layer_documents
from reports.projections import TopView


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def sample(levels, boxes=None):
    project = Project()
    model = ManualLayer(box(0, 0, 400, 300), project.pallet, project.bundle,
                        levels[0], levels=levels)
    return single_pallet(project, model, boxes=boxes)


def test_order_independent_groups_and_incomplete_top():
    a = ManualPlacement(0, 0)
    b = ManualPlacement(400, 0)
    c = replace(a, half_turned=True)
    data = sample([[a, b], [c, b], [b, a], [b, c], [a, b]], boxes=193)
    docs = layer_documents(data)
    assert [(g.code, g.numbers, g.boxes) for g, _ in docs] == [
        ("A", (1, 3), 40), ("B", (2, 4), 40), ("C", (5,), 33)]
    assert docs[0][0].elevations == (144, 544)
    assert docs[-1][0].short_boxes == 13
    assert "13 из 20" in docs[-1][1].footer
    assert len({doc.pages[0].figure_height for _, doc in docs}) == 1
    assert all("A → B → A → B → C" in doc.project for _, doc in docs)


def test_distinguish_flips_offsets_and_rotation():
    a = ManualPlacement(0, 0)
    levels = [[a], [replace(a, flipped=True)], [replace(a, x_mm=0.001)],
              [replace(a, rotated=True)], [a]]
    groups = group_layers(TopView(sample(levels)))
    assert [g.numbers for g in groups] == [(1, 5), (2,), (3,), (4,)]


def test_repeated_levels_continue_table_and_more_than_26_codes():
    data = sample([[ManualPlacement(0, 0)]] * 48)
    (group, doc), = layer_documents(data)
    assert group.numbers == tuple(range(1, 49))
    assert len(doc.pages) > 1
    assert [int(r.cells[0]) for page in doc.pages for r in page.rows] == list(group.numbers)
    groups = group_layers(TopView(sample([[ManualPlacement(i, 0)] for i in range(27)])))
    assert groups[-1].code == "AA"
