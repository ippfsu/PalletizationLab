from dataclasses import replace

import pytest
from shapely import Polygon, box

from models.project import PalletSettings, Project
from optimization.balance import Balance
from optimization.mixed import Placement, pack
from optimization.mixed_contours import Column, _Search, _overlaps
from optimization.search_control import SearchControl, SearchStopped
from tests.test_mixed import item


@pytest.mark.parametrize("counts, expected_calls", [((9,), [1]), ((8, 1), [2, 1])])
def test_repeated_pallets_and_partial_tail(monkeypatch, counts, expected_calls):
    project = Project(pallet=PalletSettings(200, 100, 10, 110),
                      order=[item(100, 100, 100, n) for n in counts])
    calls = []
    original = Balance.improve

    def counted(self, pallet):
        calls.append(len(pallet))
        return original(self, pallet)

    monkeypatch.setattr(Balance, "improve", counted)
    pallets, rest = pack(project, control=SearchControl())
    # A single-product full pallet already uses the centered single-pallet pattern.
    assert calls == expected_calls
    assert rest == [0] * len(counts) and list(map(len, pallets)) == [2, 2, 2, 2, 1]
    assert pallets[0] == pallets[1] and pallets[0] is not pallets[1]


def test_touch_notch_and_small_overlap():
    zone = Polygon([(0, 0), (2, 0), (2, 1), (1, 1), (1, 2), (0, 2)])
    col = Column(Placement(0, 0, 0, 0, False), zone, 1, zone)
    assert not _overlaps(box(2, 0, 3, 1), [col])
    assert not _overlaps(box(1, 1, 2, 2), [col])
    assert _overlaps(box(1-1e-6, 1, 2, 2), [col])
    assert _overlaps(box(1, 1, 2, 2), [replace(col, zone=box(0, 0, 2, 2))])


@pytest.mark.parametrize("cancel", [True, False])
def test_cached_search_still_checks_limits(cancel):
    control = SearchControl()
    search = _Search(Project(order=[item(100, 50, 100, 10)]), control)
    first = search.place(0, [], 0)
    assert search.place(0, [], 0).zone is first.zone
    assert search.place(0, [], 1).bounds != first.bounds
    if cancel:
        control.cancel()
    else:
        control.start_timer(0)
    with pytest.raises(SearchStopped):
        search.place(0, [], 0)
