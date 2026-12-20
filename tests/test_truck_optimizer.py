from itertools import combinations

import pytest

from optimization.truck import LoadedPallet, optimize_truck


def load(length, width, height=1800, count=20, pallet=LoadedPallet(1200, 800, 1700, 100)):
    return optimize_truck(length_mm=length, width_mm=width, height_mm=height,
                          count=count, pallet=pallet)


def test_exact_fill_and_box_count():
    result = load(2400, 1600, 1700)
    assert len(result.placements) == 4
    assert result.remaining == 16
    assert result.boxes == 400
    assert result.fill_percent == 100


def test_rotate_pallet_to_fit():
    result = load(800, 1200)
    pallet, = result.placements
    assert pallet.rotated
    assert (pallet.length_mm, pallet.width_mm) == (800, 1200)


def test_height_and_overhang_envelope_can_prevent_fit():
    high = load(2400, 1600, 1699)
    assert not high.placements and "выше" in high.notice
    wide = load(1200, 800, pallet=LoadedPallet(1201, 800, 1700, 100))
    assert not wide.placements and wide.remaining == 20


def test_mixed_orientations_on_custom_floor_do_not_overlap():
    result = load(10, 5, pallet=LoadedPallet(3, 2, 1, 10))
    assert len(result.placements) == 8
    assert {p.rotated for p in result.placements} == {True, False}
    for p in result.placements:
        assert 0 <= p.x_mm < p.right <= 10
        assert 0 <= p.y_mm < p.top <= 5
    for a, b in combinations(result.placements, 2):
        assert a.right <= b.x_mm or b.right <= a.x_mm or a.top <= b.y_mm or b.top <= a.y_mm


def test_requested_count_limits_loading_even_in_large_truck():
    result = load(100_000, 100_000, count=2, pallet=LoadedPallet(0.01, 0.01, 1, 5))
    assert len(result.placements) == 2 and result.remaining == 0
    assert result.boxes == 10


def test_invalid_dimensions_and_counts():
    with pytest.raises(ValueError):
        load(0, 100)
    with pytest.raises(ValueError):
        load(100, 100, count=0)


def test_cancel_truck_keeps_best_completed_scheme():
    from optimization.search_control import SearchControl

    def stop_before_second_direction(percent, message):
        if percent > 0:
            control.cancel()

    control = SearchControl(on_progress=stop_before_second_direction)
    result = optimize_truck(length_mm=10, width_mm=5, height_mm=1, count=20,
                            pallet=LoadedPallet(4, 3, 1, 10), control=control)
    assert control.stop_reason == "Расчёт отменён."
    assert len(result.placements) == 3
    assert result.boxes == 30


def test_distinct_footprints_and_heights():
    from optimization.search_control import SearchControl
    from optimization.truck import optimize_order_truck

    loads = [LoadedPallet(800, 1200, 1700, 35), LoadedPallet(1200, 800, 2400, 70),
             LoadedPallet(1300, 800, 900, 13)]
    result = optimize_order_truck(length_mm=2500, width_mm=800, height_mm=2000,
                                  loads=loads, control=SearchControl())
    assert result.numbers == (1, 3)
    assert result.remaining == 1 and result.boxes == 48
    assert result.placements[0].rotated
    assert result.placements[0].right <= result.placements[1].x_mm
    assert result.fill_percent == 100


def test_gap_between_pallets_only():
    def fit(length, gap):
        return optimize_truck(length_mm=length, width_mm=800, height_mm=2000, count=2,
                              pallet=LoadedPallet(1200, 800, 1700, 100), gap_mm=gap)

    assert fit(2400, 0) == load(2400, 800, count=2)
    assert fit(2400, 0.01).boxes == 100
    result = fit(2420, 20)
    assert result.boxes == 200 and result.area_mm2 == 1920000
    assert result.fill_percent == pytest.approx(240000 / 2420)
    assert result.placements[1].right == 2420
    for gap in (-1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            fit(2400, gap)


def test_gap_mixed_dimensions_and_rotation():
    from optimization.search_control import SearchControl
    from optimization.truck import optimize_order_truck

    loads = [LoadedPallet(800, 1200, 1000, 20), LoadedPallet(900, 800, 1000, 30)]
    result = optimize_order_truck(length_mm=2112.5, width_mm=800, height_mm=1200,
                                  loads=loads, gap_mm=12.5, control=SearchControl())
    left, right = sorted(result.placements, key=lambda p: p.x_mm)
    assert right.x_mm - left.right == 12.5 and right.right == 2112.5
    assert result.area_mm2 == 2100 * 800 and result.boxes == 50
    for rect, number in zip(result.placements, result.numbers):
        assert rect.rotated == (number == 1)


def test_mixed_truck_compares_full_plans_by_used_length():
    from optimization.search_control import SearchControl
    from optimization.truck import optimize_order_truck

    loads = ([LoadedPallet(1200, 800, 1744, 1280)] * 6 +
             [LoadedPallet(1200, 800, 544, 320)] +
             [LoadedPallet(1351, 807.5, 1744, 320)] * 12 +
             [LoadedPallet(1351, 807.5, 944, 160)])
    result = optimize_order_truck(length_mm=13600, width_mm=2450, height_mm=2700,
                                  loads=loads, control=SearchControl())
    assert sorted(result.numbers) == list(range(1, 21))
    assert result.boxes == 12000 and not result.remaining
    assert max(r.right for r in result.placements) <= 9004
    assert all(0 <= r.y_mm < r.top <= 2450 for r in result.placements)
    for a, b in combinations(result.placements, 2):
        assert a.right <= b.x_mm or b.right <= a.x_mm or a.top <= b.y_mm or b.top <= a.y_mm
