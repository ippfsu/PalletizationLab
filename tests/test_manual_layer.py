import pytest
from shapely.geometry import Polygon, box

from models.manual_layer import ManualLayer, ManualPlacement
from models.project import BundleSettings, PalletSettings, Project
from storage.project_manager import load_project, save_project


def layer(geometry, placements=(), overhang=0, height=744):
    pallet = PalletSettings(length_mm=100, width_mm=100, max_total_height_mm=height,
                            max_overhang_mm=overhang)
    return ManualLayer(geometry, pallet, BundleSettings(), placements)


def test_touching_is_allowed_and_intersection_is_reported():
    manual = layer(box(0, 0, 20, 20), [ManualPlacement(0, 0), ManualPlacement(20, 0)])
    assert not manual.warnings()
    manual.placements[1] = ManualPlacement(19, 0)
    assert "пересекаются" in manual.warnings()
    assert manual.summary()[0] == pytest.approx(7.8)


def test_identical_rotated_profiles_can_interlock_in_a_cutout():
    profile = Polygon([(0, 0), (40, 0), (40, 10), (10, 10), (10, 40), (0, 40)])
    manual = layer(profile, [ManualPlacement(0, 0)])
    rotated = ManualPlacement(10, 10, True)
    assert manual.profile(rotated).bounds == (10, 10, 50, 50)
    manual.placements.append(rotated)
    assert not manual.warnings()


def test_hole_is_excluded_from_contact_area():
    profile = Polygon([(0, 0), (20, 0), (20, 20), (0, 20)],
                      holes=[[(5, 5), (15, 5), (15, 15), (5, 15)]])
    manual = layer(profile, [ManualPlacement(-10, 0)], overhang=10)
    fill, edges, outside, support = manual.summary()
    assert fill == pytest.approx(1.5)
    assert edges == [10, 0, 0, 0]
    assert outside == pytest.approx(150)
    assert support == pytest.approx(50)


def test_rotation_and_overhang_limit():
    manual = layer(box(10, 15, 40, 35), overhang=5)
    rotated = ManualPlacement(85, 0, True)
    assert manual.profile(rotated).bounds == (85, 0, 105, 30)
    manual.placements.append(rotated)
    assert not manual.warnings()
    manual.placements[0] = ManualPlacement(85.01, 0, True)
    assert "За рабочей областью" in manual.warnings()
    assert manual.layers == 3
    low = layer(box(0, 0, 20, 20), [ManualPlacement(0, 0)], height=300)
    assert "высоты" in low.warnings()
    assert low.layers == 1


def test_manual_scheme_round_trip_with_legacy_defaults(tmp_path):
    project = Project.from_dict({})
    assert project.manual_layer == []
    assert project.manual_active is False
    project.manual_layer = [ManualPlacement(5, 10, True)]
    project.manual_active = True
    restored, _ = load_project(save_project(project, tmp_path))
    assert restored.manual_layer == project.manual_layer
    assert restored.manual_active is True


def test_legacy_manual_checksum_and_new_orientations():
    from storage.results import digest, inputs, validate_single
    old = dict(x_mm=10, y_mm=25, rotated=True)
    project = Project.from_dict(dict(manual_active=True, manual_layer=[old]))
    project.results["single_v1"] = digest(inputs(project), True, [old])
    validate_single(project)
    assert project.manual_active
    project.manual_layer = [ManualPlacement(10, 25, True, True, True)]
    restored = Project.from_dict(project.to_dict())
    assert restored.manual_layer == project.manual_layer
    validate_single(restored)
    assert not restored.manual_active
