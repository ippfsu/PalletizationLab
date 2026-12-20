from pathlib import Path

import ezdxf
import pytest

from geometry.dxf_importer import DxfImportError, import_dxf


def save_dxf(tmp_path: Path, builder, units_code=4) -> Path:
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = units_code
    builder(doc.modelspace())
    path = tmp_path / "sample.dxf"
    doc.saveas(path)
    return path


def test_closed_rectangle_from_polyline(tmp_path):
    path = save_dxf(
        tmp_path,
        lambda msp: msp.add_lwpolyline([(0, 0), (120, 0), (120, 80), (0, 80)], close=True),
    )
    result = import_dxf(path)
    candidate = result.candidates[0]
    assert candidate.area_mm2 == pytest.approx(9600)
    assert candidate.length_mm == pytest.approx(120)
    assert candidate.width_mm == pytest.approx(80)
    assert candidate.holes_count == 0


def test_inner_circle_is_preserved_as_hole(tmp_path):
    def build(msp):
        msp.add_lwpolyline([(0, 0), (100, 0), (100, 80), (0, 80)], close=True)
        msp.add_circle((50, 40), 10)

    result = import_dxf(save_dxf(tmp_path, build))
    candidate = result.candidates[0]
    assert candidate.holes_count == 1
    assert candidate.area_mm2 == pytest.approx(100 * 80 - 3.14159 * 100, rel=2e-3)


def test_partition_line_does_not_split_external_contour(tmp_path):
    def build(msp):
        msp.add_lwpolyline([(0, 0), (100, 0), (100, 80), (0, 80)], close=True)
        msp.add_line((50, 0), (50, 80))

    result = import_dxf(save_dxf(tmp_path, build))
    assert len(result.candidates) == 1
    assert result.candidates[0].area_mm2 == pytest.approx(8000)
    assert result.unresolved_endpoint_count == 0


def test_separate_external_contours_require_selection(tmp_path):
    def build(msp):
        msp.add_lwpolyline([(0, 0), (100, 0), (100, 80), (0, 80)], close=True)
        msp.add_lwpolyline([(200, 0), (240, 0), (240, 30), (200, 30)], close=True)

    result = import_dxf(save_dxf(tmp_path, build))
    assert len(result.candidates) == 2
    assert any("Выберите нужный" in warning for warning in result.warnings)


def test_inch_drawing_units_are_converted_to_mm(tmp_path):
    path = save_dxf(
        tmp_path,
        lambda msp: msp.add_lwpolyline([(0, 0), (10, 0), (10, 5), (0, 5)], close=True),
        units_code=1,
    )
    result = import_dxf(path)
    candidate = result.candidates[0]
    assert candidate.length_mm == pytest.approx(254)
    assert candidate.width_mm == pytest.approx(127)
    assert candidate.area_mm2 == pytest.approx(32258)


def test_open_rectangle_endpoints_within_one_mm_are_joined(tmp_path):
    def build(msp):
        msp.add_line((0, 0), (100, 0))
        msp.add_line((100.4, 0), (100, 80))
        msp.add_line((100, 80), (0, 80))
        msp.add_line((0, 80), (0, 0.4))

    result = import_dxf(save_dxf(tmp_path, build))
    assert len(result.candidates) == 1
    assert result.snapped_endpoint_joins >= 2
    assert result.candidates[0].area_mm2 == pytest.approx(8000, rel=0.01)


def test_gap_over_one_mm_is_not_silently_closed(tmp_path):
    def build(msp):
        msp.add_line((0, 0), (100, 0))
        msp.add_line((101.5, 0), (100, 80))
        msp.add_line((100, 80), (0, 80))
        msp.add_line((0, 80), (0, 0))

    with pytest.raises(DxfImportError, match="замкнутого контура"):
        import_dxf(save_dxf(tmp_path, build))


def test_circle_entity_creates_closed_contour(tmp_path):
    result = import_dxf(save_dxf(tmp_path, lambda msp: msp.add_circle((10, 20), 25)))
    candidate = result.candidates[0]
    assert candidate.area_mm2 == pytest.approx(3.14159265 * 625, rel=2e-3)
    assert candidate.length_mm == pytest.approx(50)


def test_polyline_ellipse_and_spline_entities_are_supported(tmp_path):
    def build(msp):
        msp.add_polyline2d([(0, 0), (100, 0), (100, 60), (0, 60)], close=True)

    result = import_dxf(save_dxf(tmp_path, build))
    assert result.candidates[0].area_mm2 == pytest.approx(6000)


def test_ellipse_entity_is_supported(tmp_path):
    def build(msp):
        msp.add_ellipse((0, 0), (50, 0), ratio=0.5)

    result = import_dxf(save_dxf(tmp_path, build))
    assert result.candidates[0].length_mm == pytest.approx(100)
    assert result.candidates[0].width_mm == pytest.approx(50)


def test_closed_spline_entity_is_supported(tmp_path):
    def build(msp):
        msp.add_spline(
            fit_points=[(0, 0), (50, 0), (50, 50), (0, 50), (0, 0)],
            degree=3,
        )

    result = import_dxf(save_dxf(tmp_path, build))
    assert len(result.candidates) == 1
    assert result.candidates[0].area_mm2 > 1500


def test_open_endpoint_can_snap_to_middle_of_another_entity(tmp_path):
    def build(msp):
        msp.add_line((0, 0), (100, 0))
        msp.add_line((100.5, 0.5), (100, 80))
        msp.add_line((100, 80), (0, 80))
        msp.add_line((0, 80), (0, 0))

    result = import_dxf(save_dxf(tmp_path, build))
    assert len(result.candidates) == 1
    assert result.candidates[0].area_mm2 == pytest.approx(8000, rel=0.01)


def test_calculation_snapshot_expires_after_job(tmp_path):
    from geometry.dxf_importer import calculation_files

    def write(width):
        return save_dxf(tmp_path, lambda m: m.add_lwpolyline(
            [(0, 0), (width, 0), (width, 60), (0, 60)], close=True))

    path = write(100)
    with calculation_files():
        original = import_dxf(path)
        write(200)
        assert import_dxf(path) is original
    with calculation_files():
        assert import_dxf(path).candidates[0].length_mm == 200
