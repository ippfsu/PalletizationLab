import pytest
from optimization.rectangular import optimize_rectangular, _valid_nonoverlap


def run(**overrides):
    args = dict(pallet_length_mm=1200, pallet_width_mm=800, base_height_mm=144,
                max_total_height_mm=1800, bundle_length_mm=400, bundle_width_mm=300,
                bundle_height_mm=200, boxes_per_bundle=20)
    args.update(overrides)
    return optimize_rectangular(**args)


def test_fits_rectangles_without_overlap_and_reports_layers():
    variants = run()
    assert variants
    best = variants[0]
    assert best.bundles_per_layer > 0
    assert best.layers == 8
    assert best.total_height_mm <= 1800
    assert _valid_nonoverlap(best.placements)
    assert best.total_boxes == best.total_bundles * 20


def test_rotation_is_used_when_only_rotated_orientation_fits():
    variants = run(pallet_length_mm=500, pallet_width_mm=700,
                   bundle_length_mm=700, bundle_width_mm=500)
    assert variants
    assert any(p.rotated for p in variants[0].placements)


def test_overhang_is_bounded_by_user_limit():
    variants = run(pallet_length_mm=500, pallet_width_mm=500,
                   bundle_length_mm=600, bundle_width_mm=300,
                   max_overhang_mm=50)
    assert variants
    assert variants[0].max_overhang_mm <= 50.000001


def test_zero_overhang_forbids_placements_outside_pallet():
    variants = run(pallet_length_mm=500, pallet_width_mm=500,
                   bundle_length_mm=600, bundle_width_mm=300,
                   max_overhang_mm=0)
    assert variants == []


def test_height_limit_rejects_bundle_that_does_not_fit():
    with pytest.raises(ValueError, match="не помещается по высоте"):
        run(bundle_height_mm=1700)


def test_invalid_dimensions_are_rejected():
    with pytest.raises(ValueError):
        run(bundle_length_mm=0)


def test_returns_distinct_variants():
    variants = run()
    signatures = [frozenset((round(p.x_mm, 2), round(p.y_mm, 2), p.length_mm, p.width_mm) for p in v.placements) for v in variants]
    assert len(signatures) == len(set(signatures))


def test_clean_layout_has_zero_overhang():
    variants = run(pallet_length_mm=1200, pallet_width_mm=800,
                   bundle_length_mm=400, bundle_width_mm=300)
    assert any(v.max_overhang_mm == 0 for v in variants)


def test_max_density_and_max_boxes_are_separate_objectives():
    boxes = run(objective="max_boxes")
    density = run(objective="max_density")
    assert boxes[0].objective == "max_boxes"
    assert density[0].objective == "max_density"
    assert boxes[0].total_boxes >= 0 and density[0].fill_percent >= 0


def test_extreme_candidate_count_is_rejected_with_clear_message():
    with pytest.raises(ValueError, match="25 000"):
        run(bundle_length_mm=1, bundle_width_mm=1)


def test_swapping_bundle_length_and_width_keeps_same_physical_layouts():
    a = run(bundle_length_mm=400, bundle_width_mm=300)
    b = run(bundle_length_mm=300, bundle_width_mm=400)
    def sig(v):
        return frozenset((round(p.x_mm, 3), round(p.y_mm, 3),
                          round(p.length_mm, 3), round(p.width_mm, 3)) for p in v.placements)
    assert [sig(v) for v in a] == [sig(v) for v in b]
    assert [v.bundles_per_layer for v in a] == [v.bundles_per_layer for v in b]


def test_every_placement_respects_exact_overhang_limit():
    variants = run(pallet_length_mm=500, pallet_width_mm=500,
                   bundle_length_mm=600, bundle_width_mm=300,
                   max_overhang_mm=25)
    for variant in variants:
        for p in variant.placements:
            assert p.x_mm >= -25.000001
            assert p.y_mm >= -25.000001
            assert p.right <= 525.000001
            assert p.top <= 525.000001


def test_rotated_regular_grid_finds_obvious_8_bundle_layout_on_1200x800():
    variants = optimize_rectangular(
        pallet_length_mm=1200, pallet_width_mm=800,
        base_height_mm=144, max_total_height_mm=1800,
        bundle_length_mm=400, bundle_width_mm=300,
        bundle_height_mm=10, boxes_per_bundle=20,
        max_overhang_mm=0, objective="max_boxes",
    )
    assert variants
    best = variants[0]
    assert best.bundles_per_layer == 8
    assert best.fill_percent == 100.0
    assert all(p.length_mm == 300 and p.width_mm == 400 for p in best.placements)
    assert sorted({round(p.x_mm, 6) for p in best.placements}) == [0, 300, 600, 900]
    assert sorted({round(p.y_mm, 6) for p in best.placements}) == [0, 400]


def test_support_area_uses_union_without_double_counting():
    from optimization.rectangular import RectPlacement, _union_intersection_area
    upper = RectPlacement(0, 0, 100, 100, False)
    lower = [
        RectPlacement(0, 0, 60, 100, False),
        RectPlacement(40, 0, 60, 100, False),
    ]
    assert _union_intersection_area(upper, lower) == 10000


def test_support_percent_detects_partial_support():
    from optimization.rectangular import RectPlacement, _minimum_support_percent
    upper = [RectPlacement(50, 0, 100, 100, False)]
    lower = [RectPlacement(0, 0, 100, 100, False)]
    assert _minimum_support_percent(upper, lower) == 50


def test_alternating_schedule_requires_support_threshold_in_both_directions():
    from optimization.rectangular import RectPlacement, _make_layer_schedule
    base = [RectPlacement(0, 0, 100, 100, False), RectPlacement(100, 0, 100, 100, False)]
    shifted = [RectPlacement(50, 0, 100, 100, False), RectPlacement(150, 0, 100, 100, False)]
    schedule, support, used = _make_layer_schedule(base, [shifted], 4, True, 50)
    assert used is True
    assert support == 50
    assert schedule == [base, shifted, base, shifted]
    schedule, support, used = _make_layer_schedule(base, [shifted], 4, True, 95)
    assert used is False
    assert support == 100
    assert schedule == [base, base, base, base]


def test_alternate_layers_option_can_be_disabled():
    variants = run(alternate_layers=False)
    assert variants
    assert all(not v.alternating_used for v in variants)
    assert all(len(v.layer_placements) == v.layers for v in variants)
    assert all(v.total_bundles == v.bundles_per_layer * v.layers for v in variants)


def test_minimum_support_validation():
    with pytest.raises(ValueError, match="Минимальная опора"):
        run(minimum_support_percent=101)


def test_half_turn_fallback_centers_layer_and_uses_50_percent_support(monkeypatch):
    # Isolate the fallback even when a regular pair also meets the lower threshold.
    from optimization import rectangular
    monkeypatch.setattr(rectangular, "_make_layer_schedule",
                        lambda base, others, n, *args, **kw: ([base]*n, 100., False))
    best = run(minimum_support_percent=50, pallet_length_mm=400, pallet_width_mm=500,
               bundle_length_mm=300, bundle_width_mm=200)[0]
    a, b = best.layer_placements[:2]
    assert best.alternating_used
    assert best.minimum_support_percent == pytest.approx(200 / 3)
    assert [(p.x_mm, p.y_mm) for p in b] == [(100, 300), (200, 0), (0, 0)]
    assert [p.rotated for p in b] == [p.rotated for p in a]
    assert all(p.half_turned for p in b)
    assert best.layer_placements[:4] == [a, b, a, b]
    assert best.to_dict()["layer_placements"][1][0]["half_turned"]


def test_half_turn_fallback_keeps_identical_layers_when_support_is_below_50_percent():
    compact, sparse = run(pallet_length_mm=300, pallet_width_mm=500,
                          bundle_length_mm=200, bundle_width_mm=150)[:2]
    assert compact.bundles_per_layer == sparse.bundles_per_layer == 4
    assert compact.footprint_area == 120000 and sparse.footprint_area == 150000
    assert not sparse.alternating_used
    assert all(layer == sparse.placements for layer in sparse.layer_placements)


def test_half_turn_preserves_dxf_orientation_information_for_a_single_bundle():
    best = run(pallet_length_mm=400, pallet_width_mm=300)[0]
    assert best.bundles_per_layer == 1
    assert best.alternating_used
    assert best.minimum_support_percent == 100
    assert not best.layer_placements[0][0].half_turned
    assert best.layer_placements[1][0].half_turned


def test_display_centres_all_layers_and_reports_actual_overhang():
    best = run(max_overhang_mm=50, minimum_support_percent=50)[0]
    assert best.alternating_used
    assert best.display_offset() == (0, 0)
    metrics = best.display_metrics()
    assert metrics.overhang_left_mm == pytest.approx(50)
    assert metrics.overhang_right_mm == pytest.approx(50)
    assert metrics.max_overhang_mm == pytest.approx(50)


def test_rectangular_variant_can_restore_legacy_and_half_turned_placements():
    from optimization.rectangular import RectPackingVariant

    best = run(pallet_length_mm=400, pallet_width_mm=500,
               bundle_length_mm=300, bundle_width_mm=200)[0]
    data = best.to_dict()
    assert RectPackingVariant.from_dict(data).to_dict() == data
    data.pop("layer_placements")
    for item in data["placements"]:
        item.pop("half_turned")
    restored = RectPackingVariant.from_dict(data)
    assert not restored.layer_placements
    assert not any(p.half_turned for p in restored.placements)


def test_cancel_after_first_grid_returns_valid_partial_pallet():
    from optimization.search_control import SearchControl

    def stop_after_first(percent, message):
        if percent > 0:
            control.cancel()

    control = SearchControl(on_progress=stop_after_first)
    best = run(control=control)[0]
    assert control.stop_reason == "Расчёт отменён."
    assert _valid_nonoverlap(best.placements)
    assert best.max_overhang_mm == 0
    assert best.layers == 8
    assert not best.alternating_used


def test_cancellation_during_support_check_preserves_best_base():
    from optimization.search_control import SearchControl

    def stop_on_support(percent, message):
        if percent >= 65:
            control.cancel()

    control = SearchControl(on_progress=stop_on_support)
    best = run(control=control)[0]
    assert control.stop_reason
    assert best.bundles_per_layer == 8
    assert all(layer is best.placements for layer in best.layer_placements)


def test_expired_deadline_returns_no_unverified_result():
    from optimization.search_control import SearchControl

    control = SearchControl(limit_seconds=0)
    assert run(control=control) == []
    assert control.stop_reason == "Истёк лимит времени."


def test_compact_cycle_round_trip_keeps_half_turn_and_reuses_layers():
    from optimization.rectangular import RectPackingVariant

    best = run(pallet_length_mm=400, pallet_width_mm=300)[0]
    assert best.layer_placements[1][0].half_turned
    data = best.to_dict(compact=True)
    assert len(data["layer_cycle"]) == 2
    assert "layer_placements" not in data
    restored = RectPackingVariant.from_dict(data)
    assert restored.to_dict() == best.to_dict()
    assert restored.layer_placements[0] is restored.layer_placements[2]

@pytest.mark.parametrize("objective", ["max_boxes", "max_density"])
@pytest.mark.parametrize("alternate", [True, False])
def test_equal_load_prefers_smallest_envelope(objective, alternate):
    first, second = run(bundle_length_mm=250, bundle_width_mm=150,
                        objective=objective, alternate_layers=alternate)[:2]
    assert first.bundles_per_layer == second.bundles_per_layer == 24
    assert first.footprint_area == 900000 < second.footprint_area
    assert first.name == "Вариант 1"


@pytest.mark.parametrize("length,width", [(286, 253), (253, 286)])
def test_vertical_prefers_compact_loaded_pallet_at_equal_capacity(length, width):
    variants = run(bundle_length_mm=length, bundle_width_mm=width, max_overhang_mm=100,
                   layer_mode="vertical", objective="max_boxes")
    best = variants[0].display_metrics()
    assert best.bundles_per_layer == 15 and best.total_bundles == 120
    assert best.overhang_left_mm == best.overhang_right_mm == 32.5
    assert best.overhang_front_mm == best.overhang_back_mm == 29
    assert best.footprint_area == 1265 * 858
    assert [v.footprint_area for v in variants] == sorted(v.footprint_area for v in variants)
