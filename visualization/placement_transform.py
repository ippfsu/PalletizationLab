"""Display-only transforms; optimizer coordinates and measurements stay unchanged."""


def centered_load_offset(bounds: tuple[float, float, float, float],
                         pallet_length_mm: float,
                         pallet_width_mm: float) -> tuple[float, float]:
    """Return a translation that centres the complete load bounds on the pallet."""
    min_x, min_y, max_x, max_y = bounds
    load_center_x = (min_x + max_x) / 2.0
    load_center_y = (min_y + max_y) / 2.0
    return pallet_length_mm / 2.0 - load_center_x, pallet_width_mm / 2.0 - load_center_y


def place_dxf_profile(geometry, placement, dx: float, dy: float):
    """Orient the DXF profile and align its bounds with the placement."""
    from shapely import affinity

    angle = 90 * placement.rotated + 180 * placement.half_turned
    if angle:
        geometry = affinity.rotate(geometry, angle, origin=(0, 0))
    min_x, min_y, _, _ = geometry.bounds
    return affinity.translate(geometry, xoff=placement.x_mm + dx - min_x,
                              yoff=placement.y_mm + dy - min_y)
