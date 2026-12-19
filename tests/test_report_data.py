from dataclasses import replace

import pytest
from shapely import box

from models.manual_layer import ManualLayer, ManualPlacement
from models.project import Project, OrderItem, BundleSettings
from optimization.mixed import Placement
from optimization.rectangular import optimize_rectangular
from optimization.search_control import SearchControl
from reports.data import single_pallet, mixed_pallets, truck_data
from tests.test_box_order import plan, truck
from visualization.pallet_scene import prepare_pallet_scene
from visualization.box_order import trim_scene


def test_single_report_uses_display_coordinates_and_short_height():
    project = Project()
    variant = optimize_rectangular(pallet_length_mm=1200, pallet_width_mm=800, base_height_mm=144,
                                   max_total_height_mm=1800, bundle_length_mm=400,
                                   bundle_width_mm=300, bundle_height_mm=200, boxes_per_bundle=20)[0]
    data = single_pallet(project, variant, boxes=147)
    scene = trim_scene(prepare_pallet_scene(variant, control=SearchControl()), 147, 20)
    assert sorted((p.x, p.y, p.z) for p in data.positions) == sorted(
        tuple(point) for batch in scene.batches for point in batch.origins)
    assert data.boxes == 147 and data.parts[0].short_boxes == 7
    assert data.parts[0].bundles == 8
    assert data.positions[-1].height_mm == 70


def test_manual_report_preserves_transform_and_levels():
    project = Project()
    levels = [[ManualPlacement(400*i, 0) for i in range(n)] for n in (3, 2)]
    levels.append([ManualPlacement(0, 0, True, True, True)])
    variant = ManualLayer(box(0, 0, 400, 300), project.pallet, project.bundle,
                          levels[0], levels=levels)
    data = single_pallet(project, variant, boxes=103)
    assert data.levels == (144, 344, 544)
    assert data.positions[-1].angle == 270 and data.positions[-1].flipped
    assert data.height_mm == 574 and data.boxes == 103
    with pytest.raises(ValueError):
        single_pallet(project, variant, boxes=121)


def test_mixed_report_counts_short_bundle_once_and_snapshots_values():
    row = OrderItem("Короб", 2, BundleSettings())
    row.set_boxes(27)
    project = Project(order=[row])
    p = Placement(0, 12, 34, 144, False, True, True)
    with pytest.raises(ValueError, match="место неполной"):
        list(mixed_pallets(project, [[p], [p]]))
    a, b = mixed_pallets(project, [[p], [replace(p, short_boxes=7)]])
    assert (a.positions[0].height_mm, b.positions[0].height_mm) == (200, 70)
    row.name = "Другая позиция"
    assert (a.boxes, b.boxes, b.number) == (20, 7, 2)
    assert b.parts[0].name == "Короб"
    assert b.positions[0].angle == 180 and b.positions[0].flipped


def test_truck_snapshot_reconciles_loaded_types_and_remainder():
    order = plan(645)
    layout = truck(order)
    report = truck_data("Проверка", (2400, 800, 600), 0, layout, order=order)
    assert report.labels == (0, 0) and report.remaining_boxes == 5
    with pytest.raises(ValueError):
        truck_data("Проверка", (2400, 800, 600), 0, replace(layout, boxes=639), order=order)
