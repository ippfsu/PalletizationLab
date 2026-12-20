"""Checks shared by the two manual editors. All dimensions are in mm."""
from collections import defaultdict
from dataclasses import dataclass, field

from shapely import Polygon, STRtree, union_all


def contact_fraction(material, support):
    return min(1., material.intersection(support).area / material.area)


@dataclass
class Report:
    errors: dict = field(default_factory=dict)
    invalid: set = field(default_factory=set)
    hole: bool = False
    minimum: tuple | None = None
    contacts: dict = field(default_factory=dict)
    regions: dict = field(default_factory=lambda: defaultdict(list))

    def add(self, reason, *keys):
        self.errors.setdefault(reason, keys)
        self.invalid.update(keys)

    def message(self):
        return " · ".join(f"{reason} (Z={keys[0][0]:g} мм, № {keys[0][1]+1})"
                         if keys else reason for reason, keys in self.errors.items())


@dataclass
class Body:
    key: tuple  # (base elevation, index on level)
    top: float
    material: object
    bounds_only: bool = False
    short: bool = False


def collision_zone(material, bounds_only=False):
    if bounds_only:
        return material.envelope
    return Polygon(material.exterior) if material.interiors else material


def validate(bodies, envelope, base, limit, threshold, checkpoint=lambda: None):
    report = Report()
    boundary = envelope.buffer(1e-8, join_style="mitre")
    surfaces = defaultdict(list)
    levels = defaultdict(list)
    zones = [collision_zone(body.material, body.bounds_only) for body in bodies]
    tree = STRtree(zones)
    for i, body in enumerate(bodies):
        checkpoint()
        z, _ = body.key
        if not boundary.covers(body.material):
            report.regions[body.key].append(("outside", body.material.difference(envelope)))
            left, bottom, right, top = body.material.bounds
            x, y, end_x, end_y = envelope.bounds
            inset = x if left < x-1e-8 or right > end_x+1e-8 else y
            report.add(f"Нарушен отступ от края паллеты ({inset:g} мм)" if inset > 0
                       else "За рабочей областью — превышен свес", body.key)
        if z < base - 1e-8 or body.top > limit + 1e-8 or body.top <= z:
            report.add("Нарушен предел высоты", body.key)
        surfaces[round(body.top, 9)].append(body.material)
        if z > base + 1e-8:
            levels[round(z, 9)].append(body)
        for j in tree.query(zones[i]):
            if j <= i:
                continue
            other = bodies[j]
            if body.short or other.short:
                lower, upper = (body, other) if z < other.key[0] else (other, body)
                if (lower.short and upper.key[0] > lower.key[0] + 1e-8 and
                        lower.material.intersection(upper.material).area > 1e-8):
                    report.add("Неполная пачка должна быть сверху без нагрузки", lower.key, upper.key)
            if z >= other.top - 1e-8 or other.key[0] >= body.top - 1e-8:
                continue
            overlap = zones[i].intersection(zones[j])
            if overlap.area <= 1e-8:
                continue
            material = body.material.intersection(other.material)
            if material.area > 1e-8:
                overlap = material
                reason = "Контуры пачек пересекаются"
            elif any(Polygon(r).covers(b.material) for a, b in ((body, other), (other, body))
                     for r in a.material.interiors):
                report.hole = True
                reason = "Пачка внутри замкнутого отверстия"
            else:
                reason = "Пересечение габаритов в режиме DXF по габаритам"
            for key in (body.key, other.key):
                report.regions[key].append(("collision", overlap))
            report.add(reason, body.key, other.key)

    for z, level in levels.items():
        support = union_all(surfaces[z])
        for body in level:
            checkpoint()
            percent = 100 * contact_fraction(body.material, support)
            report.contacts[body.key] = percent
            if report.minimum is None or percent < report.minimum[0]:
                report.minimum = percent, z
            if percent + 1e-7 < threshold or percent == 0:
                report.regions[body.key].append(("support", body.material.difference(support)))
                report.add("Недостаточная опора", body.key)
    return report
