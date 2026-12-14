"""Combine single bundles and interlocking pairs in rows of varying height."""
from dataclasses import dataclass, replace
from math import floor

from optimization.rectangular import RectPlacement


@dataclass(frozen=True)
class Block:
    width: float
    height: float
    items: tuple[RectPlacement, ...]


def _pack_line(choices, span, control):
    """Minimum occupied length per attainable count, without a millimetre grid."""
    # For equal counts a longer choice never helps the remaining line.
    shortest = {}
    for length, count, value in choices:
        if count not in shortest or length < shortest[count][0]:
            shortest[count] = length, value
    bound = floor(span * max(n / length for n, (length, _) in shortest.items()) + 1e-8)
    lengths = [float("inf")] * (bound + 1)
    lengths[0] = 0
    back = [None] * (bound + 1)
    best = 0
    for n, used in enumerate(lengths):
        if n % 128 == 0:
            control.checkpoint()
        if used > span:
            continue
        best = n
        for count, (length, value) in shortest.items():
            total = n + count
            if total <= bound and used + length <= span and used + length < lengths[total]:
                lengths[total] = used + length
                back[total] = (n, value)
    result = []
    n = best
    while n:
        n, value = back[n]
        result.append((lengths[n], value))
    return best, result


def pack_strips(blocks, width, height, vertical, control):
    """Optimize across a strip, then combine strips along the other axis."""
    if vertical:
        width, height = height, width
    sizes = [(b.height, b.width, b) if vertical else (b.width, b.height, b)
             for b in blocks]
    rows = []
    for depth in sorted({h for _, h, _ in sizes}):
        choices = [(w, len(b.items), b) for w, h, b in sizes if h <= depth]
        count, row = _pack_line(choices, width, control)
        if count:
            rows.append((depth, count, row))
    if not rows:
        return []
    _, layout = _pack_line(rows, height, control)
    items = []
    for offset, row in layout:
        control.checkpoint()
        for start, block in row:
            x, y = (offset, start) if vertical else (start, offset)
            items.extend(replace(p, x_mm=x+p.x_mm, y_mm=y+p.y_mm) for p in block.items)
    return items
