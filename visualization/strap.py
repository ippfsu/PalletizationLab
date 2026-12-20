"""Visual strap on a rectangular bundle, in its already rotated XY frame."""

from PySide6.QtCore import QCoreApplication

STRAP_COLOR = "#267461"


def straps_visible():
    """Application preference shared by interactive views and export renderers."""
    app = QCoreApplication.instance()
    return app is None or app.property("show_strap") is not False


def strap_span(length, width):
    """Axis across the strap and its two edges. Squares use the Y direction."""
    side = max(length, width)
    half = min(6., side * .04)
    return (0 if length >= width else 1), side/2 - half, side/2 + half


def bundle_meshes(pv, size, *, show_strap=True):
    """Partition the display box so the strap lies flush on all four faces."""
    x, y, z = size
    if not show_strap:
        return pv.Box(bounds=(0, x, 0, y, 0, z)), None
    axis, start, end = strap_span(x, y)

    def section(low, high):
        bounds = [0, x, 0, y, 0, z]
        bounds[2*axis:2*axis+2] = low, high
        return pv.Box(bounds=bounds)

    body = section(0, start).append_polydata(section(end, size[axis]))
    return body, section(start, end)
