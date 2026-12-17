"""Uniform box orders use a single pallet template, even for large quantities."""
from dataclasses import dataclass, replace
from math import floor

from optimization.truck import LoadedPallet, TruckLayout, optimize_truck, check_gap


@dataclass(frozen=True)
class BoxOrder:
    template: LoadedPallet
    base: float
    layer_size: int
    bundle_height: float
    per_bundle: int
    quantity: int = 0
    layer_sizes: tuple = ()

    @property
    def pallet_count(self):
        return (self.quantity + self.template.boxes - 1) // self.template.boxes

    def load(self, boxes):
        bundles, partial = divmod(boxes, self.per_bundle)
        if self.layer_sizes:
            layers, top = 0, bundles
            for count in self.layer_sizes:
                if top < count:
                    break
                top -= count
                layers += 1
        else:
            layers, top = divmod(bundles, self.layer_size)
        height = self.base + self.bundle_height*layers
        if top:
            height += self.bundle_height
        elif partial:
            height += self.bundle_height*partial/self.per_bundle
        return replace(self.template, boxes=boxes, height_mm=height)

    @property
    def last(self):
        return self.load(self.quantity % self.template.boxes or self.template.boxes)

    def for_height(self, height):
        layers = floor((height-self.base + 1e-8)/self.bundle_height)
        bundles = sum(self.layer_sizes[:max(0, layers)]) if self.layer_sizes else layers*self.layer_size
        capacity = min(self.template.boxes, bundles*self.per_bundle)
        if capacity <= 0:
            return None
        return replace(self, template=self.load(capacity))


def load_boxes(*, order, length_mm, width_mm, height_mm, control, gap_mm=0.0):
    plan = order.for_height(height_mm)
    if plan is None:
        if order.quantity and order.last.height_mm <= height_mm and order.pallet_count == 1:
            plan = replace(order, template=order.last)
        else:
            return TruckLayout((), order.pallet_count, 0, 0, 0, "Паллета с грузом выше кузова.")
    pallet = plan.template
    # The floor area bounds the number of placements without an arbitrary order cap.
    check_gap(gap_mm)
    upper = floor((length_mm + gap_mm)*(width_mm + gap_mm) /
                  ((pallet.length_mm + gap_mm)*(pallet.width_mm + gap_mm)) + 1e-9)
    count = min(plan.pallet_count, upper) if plan.quantity else upper
    if count > 25000:
        raise ValueError("Проверьте размеры кузова и паллеты. Возможны более 25 000 мест.")
    result = optimize_truck(length_mm=length_mm, width_mm=width_mm, height_mm=height_mm,
                            count=max(1, count), pallet=pallet, order_count=True, control=control, gap_mm=gap_mm)
    boxes = min(plan.quantity, result.boxes) if plan.quantity else result.boxes
    remaining = max(0, plan.pallet_count-len(result.placements))
    return replace(result, boxes=boxes, remaining=remaining)


def shipment_types(order, result):
    """Report one representative per actual load, not one per requested pallet."""
    count = len(result.placements)
    if not count:
        return [], []
    labels = [0]*count
    loads = [order.template]
    if order.quantity and result.boxes == order.quantity and order.last != order.template:
        if count == 1:
            loads = [order.last]
        else:
            labels[-1] = 1
            loads.append(order.last)
    return labels, loads
