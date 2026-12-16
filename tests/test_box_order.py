
import pytest

from models.project import Project
from optimization.box_order import BoxOrder, load_boxes, shipment_types
from optimization.search_control import SearchControl
from optimization.truck import LoadedPallet


def plan(quantity=0):
    return BoxOrder(LoadedPallet(1200, 800, 544, 320), 144, 8, 200, 20, quantity)


def truck(order, length=2400, height=600):
    return load_boxes(order=order, length_mm=length, width_mm=800, height_mm=height,
                      control=SearchControl())


@pytest.mark.parametrize('quantity,boxes,pallets,remaining', [
    (0, 640, 2, 0), (1, 1, 1, 0), (320, 320, 1, 0),
    (321, 321, 2, 0), (640, 640, 2, 0), (641, 640, 2, 1),
    (1000000000, 640, 2, 3124998),
])
def test_box_order(quantity, boxes, pallets, remaining):
    order = plan(quantity)
    layout = truck(order)
    assert (layout.boxes, len(layout.placements), layout.remaining) == (boxes, pallets, remaining)
    labels, types = shipment_types(order, layout)
    assert sum(types[i].boxes for i in labels) == boxes


def test_height_and_partial_bundles():
    assert plan(7).last.height_mm == 214
    assert plan(167).last.height_mm == 414
    assert plan(181).last.height_mm == 544
    assert truck(plan(7), height=215).boxes == 7
    assert truck(plan(7), height=213).boxes == 0
    assert truck(plan(500), height=400).boxes == 320
    assert truck(plan(), length=48000).boxes == 40*320


def test_project_default_and_roundtrip():
    assert Project.from_dict({"truck": {"pallet_count": 1}}).box_quantity == 0
    assert Project.from_dict(Project(box_quantity=321).to_dict()).box_quantity == 321


def test_partial_dxf_above_complete_layer():
    from shapely import box
    from optimization.polygonal_stack import optimize_polygonal_stack
    from visualization.box_order import trim_scene
    from visualization.pallet_scene import prepare_pallet_scene
    shape = box(0, 0, 10, 10).difference(box(1, 1, 3, 3))
    variant = optimize_polygonal_stack(geometry=shape, pallet_length_mm=20, pallet_width_mm=10,
                                       base_height_mm=10, max_total_height_mm=70,
                                       bundle_height_mm=20, boxes_per_bundle=10)[0]
    full = prepare_pallet_scene(variant, geometry=shape, control=SearchControl())
    last = trim_scene(full, 23, 10)
    assert full.bundle_count == 6 and last.bundle_count == 3 and last.layers == 2
    partial, = [b for b in last.batches if b.origins[0, 2] == 30]
    assert max(pt[2] for pt in partial.mesh[0]) == 6


def test_different_level_sizes_and_partial_top():
    from shapely import box
    from models.manual_layer import ManualLayer, ManualPlacement
    from visualization.box_order import trim_scene
    from visualization.pallet_scene import prepare_pallet_scene
    project = Project()
    levels = [[ManualPlacement(100*i, 0) for i in range(count)] for count in (3, 2, 1)]
    layer = ManualLayer(box(0, 0, 100, 100), project.pallet, project.bundle, levels[0], levels=levels)
    full = prepare_pallet_scene(layer, geometry=layer.geometry, manual=True, control=SearchControl())
    order = BoxOrder(LoadedPallet(1200, 800, 744, 120), 144, 3, 200, 20, layer_sizes=layer.layer_sizes)
    assert order.for_height(544).template.boxes == 100
    assert order.load(103).height_mm == 574
    last = trim_scene(full, 103, 20, order.layer_sizes)
    assert last.bundle_count == 6 and last.layers == 3
    assert max(pt[2] for pt in last.batches[-1].mesh[0]) == 30
