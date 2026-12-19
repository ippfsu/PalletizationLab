from dataclasses import replace

import pytest
from shapely import box

from models.project import BundleSettings, OrderItem, Project
from reports.data import PalletData, Part, Position
from reports.steps import installation


def sample():
    project = Project()
    project.order = [OrderItem("А", 1, BundleSettings()), OrderItem("Б", 1, BundleSettings())]
    parts = tuple(Part(i, name, size, size, 100, 10, 1, 10, None, 0, 0)
                  for i, name, size in [(0, "А", 100), (1, "Б", 20)])
    poses = (Position(0, 0, 0, 144, 0, False, 100), Position(1, 40, 40, 244, 0, False, 100))
    return PalletData("Заказ", 1, (1200, 800, 144), 0, parts, poses), project


def test_short_bundle_cannot_carry_next_step():
    data, project = sample()
    part, other = data.parts
    data = replace(data, parts=(replace(part, boxes=7), other))
    with pytest.raises(ValueError, match="места неполных"):
        installation(data, project)
    short = replace(data.positions[0], height_mm=70)
    with pytest.raises(ValueError, match="без нагрузки"):
        installation(replace(data, positions=(short, data.positions[1])), project)
    extra = replace(short, x=200)
    data = replace(data, parts=(replace(part, boxes=17, bundles=2), other),
                   positions=data.positions+(extra,))
    assert [p.height_mm for p in installation(data, project).positions] == [100, 100, 70]
    assert installation(data, project) is data


def test_closed_hole_and_open_recess():
    data, project = sample()
    a, b = data.positions
    part, other = data.parts
    project.order[0].bundle.mode = "polygonal"
    project.optimization.minimum_support_percent = 0
    for end in (80, 110):
        shape = box(0, 0, 100, 100).difference(box(20, 20, end, 80))
        data = replace(data, parts=(replace(part, profile=shape), other))
        with pytest.raises(ValueError, match="опора"):
            installation(data, project)
        level = replace(data, positions=(a, replace(b, z=144)))
        if end == 80:
            with pytest.raises(ValueError, match="отверстия"):
                installation(level, project)
        else:
            assert installation(level, project) == level


def test_insertion_limits():
    data, project = sample()
    a, b = data.positions
    assert installation(data, project) == data
    with pytest.raises(ValueError, match="отступ"):
        installation(replace(data, overhang_limit_mm=-10), project)
    with pytest.raises(ValueError, match="пересекаются"):
        installation(replace(data, positions=(a, replace(b, z=200))), project)
    project.optimization.minimum_support_percent = 60
    with pytest.raises(ValueError, match="опора"):
        installation(replace(data, positions=(a, replace(b, x=90))), project)
    project.pallet.max_total_height_mm = 300
    with pytest.raises(ValueError, match="высоты"):
        installation(data, project)


def test_repeated_steps_preserve_order_and_final_height(monkeypatch):
    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QApplication
    from reports.steps import step_documents

    app = QApplication.instance() or QApplication([])
    data, project = sample()
    part, other = data.parts
    a, b = data.positions
    # The drawing order changes. The taller item on step 1 remains the highest.
    positions = [replace(b, x=300, y=0, z=144, height_mm=600)]
    for i in range(4):
        pair = [replace(a, x=x, z=144+100*i, angle=90*(i % 2)) for x in (0, 100)]
        positions.extend(reversed(pair) if i >= 2 else pair)
    data = replace(data, positions=tuple(positions),
                   parts=(replace(part, bundles=8, boxes=80), replace(other, length_mm=150, width_mm=150, height_mm=600)))
    docs = step_documents(data, project)
    assert [label for label, _ in docs] == ["Шаг 1", "Шаги 2, 4", "Шаг 3"]
    assert all("A → B → C → B" in doc.project for _, doc in docs)
    assert [doc.pages[-1].rows[-1].cells[-1] for _, doc in docs] == ["30", "40", "20"]
    assert len({doc.pages[0].figure_height for _, doc in docs}) == 1
    drawn = []
    original = QPainter.drawText

    def capture(self, *args):
        if isinstance(args[-1], str):
            drawn.append(args[-1])
        return original(self, *args)

    monkeypatch.setattr(QPainter, "drawText", capture)
    for _, doc in docs:
        assert not doc.image(0, 100).isNull()
    assert any("Высота после шага 4 — 744 мм" in s for s in drawn)
    assert not any("Опустить сверху" in s for s in drawn)


def test_step_groups_distinguish_positions_flips_and_heights():
    from reports.projections import TopView
    from reports.steps import _groups

    data, _ = sample()
    a, _ = data.positions
    variations = [{}, {"x": 1}, {"y": 1}, {"angle": 180}, {"flipped": True},
                  {"height_mm": 80}, {"item": 1}, {}]
    data = replace(data, positions=tuple(replace(a, z=144+100*i, **changes)
                                         for i, changes in enumerate(variations)))
    groups = _groups(TopView(data), data.levels)
    assert [steps for steps, _, _ in groups] == [[1, 8], [2], [3], [4], [5], [6], [7]]


def test_long_alternation_has_only_two_schemes():
    from reports.projections import TopView
    from reports.steps import _groups

    data, _ = sample()
    a, _ = data.positions
    data = replace(data, positions=tuple(replace(a, z=144+50*i, height_mm=50, angle=180*(i%2))
                                         for i in range(24)))
    groups = _groups(TopView(data), data.levels)
    assert [steps for steps, _, _ in groups] == [list(range(1, 25, 2)), list(range(2, 25, 2))]
    assert [height for _, _, height in groups] == [1294, 1344]
