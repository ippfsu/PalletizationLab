"""Bottom-up guillotine packing of rectangular bundle envelopes."""
from dataclasses import dataclass
from heapq import heappop, heappush
from math import isfinite

from optimization.search_control import SearchStopped


@dataclass(frozen=True)
class Placement:
    item: int
    x: float
    y: float
    z: float
    rotated: bool


def pack(project, *, control):
    p = project.pallet
    margin = p.max_overhang_mm
    root = (p.base_height_mm, -margin, -margin,
            p.length_mm + 2 * margin, p.width_mm + 2 * margin)
    choices = []
    remaining = []
    for i, row in enumerate(project.order):
        b = row.bundle
        l, w, h = b.box_length_mm, b.box_width_mm, b.bundle_height_mm
        if not all(isfinite(d) and d > 0 for d in (l, w, h)) or not 1 <= row.quantity <= 1000000:
            raise ValueError(f"Проверьте размеры и количество для {row.name}")
        remaining.append(row.quantity)
        for rotated, a, c in ((False, l, w), (True, w, l)):
            choices.append((i, a, c, h, rotated))
    left = total = sum(remaining)
    pallets = []
    auto = project.auto_quantity
    try:
        while left:
            spaces = [root]
            current = []
            while spaces and left:
                control.checkpoint()
                z, x, y, length, width = heappop(spaces)
                valid = (t for t in choices if (auto or remaining[t[0]])
                         and t[1] <= length and t[2] <= width and z + t[3] <= p.max_total_height_mm)
                best = max(valid, key=lambda t: (t[1]*t[2]*t[3], (length//t[1]) * (width//t[2]), t[1]),
                           default=None)
                if best is None:
                    continue
                i, a, c, h, rotated = best
                if not current:
                    pallets.append(current)
                current.append(Placement(i, x, y, z, rotated))
                if not auto:
                    remaining[i] -= 1
                    left -= 1
                if len(current) == 1 or len(current) % 256 == 0:
                    control.progress(0 if auto else 100*(total-left)//total,
                                     f"Паллета {len(pallets)} · пачек {len(current)}")
                # Disjoint strips at this elevation and a fully supported top.
                if length > a:
                    heappush(spaces, (z, x+a, y, length-a, c))
                if width > c:
                    heappush(spaces, (z, x, y+c, length, width-c))
                if z+h < p.max_total_height_mm:
                    heappush(spaces, (round(z+h, 9), x, y, a, c))
            if auto or not current:
                break
    except SearchStopped:
        if control.cancelled:
            raise
    return pallets, remaining
