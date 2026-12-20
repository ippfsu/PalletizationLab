"""Run with python -m tests.benchmark_mixed (no timing thresholds in CI)."""
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from shapely import box, union_all

from geometry.dxf_importer import calculation_files
from models.project import PalletSettings, Project
from optimization.mixed import pack
from optimization.mixed_support import MaterialSupport
from optimization.search_control import SearchControl
from tests.test_mixed import item
from tests.test_mixed_contours import profile


def benchmark(name, rows):
    project = Project(pallet=PalletSettings(1200, 800, 100, 600), order=rows)
    times = []
    signatures = set()
    for _ in range(3):
        with calculation_files():
            start = perf_counter()
            pallets, rest = pack(project, control=SearchControl())
            times.append(perf_counter()-start)
            signatures.add(sha256(repr((pallets, rest)).encode()).hexdigest())
    assert len(signatures) == 1
    with calculation_files():
        audit = MaterialSupport(project, SearchControl())
        height = max(audit.top(p) for pallet in pallets for p in pallet)
        support = min((audit.minimum(pallet) or (1., 0))[0] for pallet in pallets)
        deck = box(0, 0, 1200, 800)
        for pallet in pallets:
            for z in {p.z for p in pallet}:
                shapes = [audit.shape(p) for p in pallet if p.z == z]
                footprint = union_all(shapes)
                assert deck.covers(footprint)
                assert abs(footprint.area-sum(s.area for s in shapes)) < 1e-8
    print(name, f"{median(times)*1000:.1f} мс", len(pallets), sum(map(len, pallets)),
          rest, height, support, signatures.pop())


if __name__ == "__main__":
    benchmark("Прямоугольники", [item(300, 200, 100, 3000), item(200, 200, 100, 2200)])
    with TemporaryDirectory() as folder:
        outline = [(0, 0), (200, 0), (200, 100), (100, 100), (100, 200), (0, 200)]
        benchmark("DXF", [profile(Path(folder)/"L", outline, 117), item(105, 105, 100, 109)])
