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
    with pytest.raises(ValueError, match="без нагрузки"):
        installation(data, project)
    extra = replace(data.positions[0], x=200)
    data = replace(data, parts=(replace(part, boxes=17, bundles=2), other),
                   positions=data.positions+(extra,))
    assert [p.height_mm for p in installation(data, project).positions] == [100, 100, 70]
    assert data.positions[-1].height_mm == 100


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
