from visualization.placement_transform import centered_load_offset


def test_load_bounds_are_centred_on_pallet_without_mutating_source_bounds():
    bounds = (-50.0, 100.0, 1250.0, 700.0)
    dx, dy = centered_load_offset(bounds, 1200.0, 800.0)
    assert ((bounds[0] + bounds[2]) / 2 + dx) == 600.0
    assert ((bounds[1] + bounds[3]) / 2 + dy) == 400.0
    assert bounds == (-50.0, 100.0, 1250.0, 700.0)


def test_asymmetric_load_is_shifted_by_its_actual_bounding_box_centre():
    bounds = (0.0, 0.0, 900.0, 600.0)
    dx, dy = centered_load_offset(bounds, 1200.0, 800.0)
    assert (bounds[0] + bounds[2]) / 2 + dx == 600.0
    assert (bounds[1] + bounds[3]) / 2 + dy == 400.0


def test_half_turned_dxf_profile_rotates_the_outline_as_well_as_its_bounds():
    from shapely.geometry import Polygon

    from optimization.rectangular import RectPlacement
    from visualization.placement_transform import place_dxf_profile

    profile = Polygon([(0, 0), (4, 0), (4, 1), (1, 1), (1, 3), (0, 3)])
    placement = RectPlacement(10, 20, 3, 4, rotated=True, half_turned=True)
    expected = Polygon([(12, 27), (12, 23), (13, 23), (13, 26), (15, 26), (15, 27)])
    assert place_dxf_profile(profile, placement, 2, 3).equals(expected)
