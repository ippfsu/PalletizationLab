import json
from pathlib import Path

from models.project import Project
from storage.project_manager import load_project, save_project


def test_save_and_load_project(tmp_path: Path):
    project = Project(name="Проверка сохранения")
    project.truck.pallet_count = 28
    save_project(project, tmp_path)
    loaded, folder = load_project(tmp_path / "project.json")
    assert loaded.name == project.name
    assert loaded.truck.pallet_count == 28
    assert folder == tmp_path.resolve()


def test_json_is_utf8_and_readable(tmp_path: Path):
    project = Project(name="Паллета №1")
    save_project(project, tmp_path)
    data = json.loads((tmp_path / "project.json").read_text(encoding="utf-8"))
    assert data["name"] == "Паллета №1"


def test_dxf_is_copied_into_project_folder_and_relinked(tmp_path: Path):
    source = tmp_path / "source.dxf"
    source.write_text("DXF placeholder", encoding="utf-8")
    project_dir = tmp_path / "Project_01"
    project = Project(name="DXF project")
    project.bundle.dxf_candidate_index = 1
    save_project(project, project_dir, str(source))
    data = json.loads((project_dir / "project.json").read_text(encoding="utf-8"))
    assert data["bundle"]["dxf_source"] == "geometry/source.dxf"
    assert (project_dir / "geometry" / "source.dxf").is_file()
    loaded, _ = load_project(project_dir / "project.json")
    assert Path(loaded.bundle.dxf_source).is_file()
    assert loaded.bundle.dxf_candidate_index == 1


def test_saving_different_dxf_with_same_name_preserves_both_files(tmp_path):
    project_dir = tmp_path / "project"
    first = tmp_path / "part.dxf"
    first.write_text("original", encoding="utf-8")
    project = Project()
    save_project(project, project_dir, str(first))
    first.write_text("replacement", encoding="utf-8")
    output = save_project(project, project_dir, str(first))
    assert (project_dir / "geometry" / "part.dxf").read_text(encoding="utf-8") == "original"
    restored, _ = load_project(output)
    assert Path(restored.bundle.dxf_source).read_text(encoding="utf-8") == "replacement"


def test_changed_inputs_invalidate_signed_single_layout(tmp_path):
    from storage.results import single_key
    project = Project()
    project.results["rectangular_variants"] = [{"name": "A"}]
    project.results["single_v1"] = single_key(project)
    project.pallet.width_mm += 10
    restored, _ = load_project(save_project(project, tmp_path))
    assert "rectangular_variants" not in restored.results


def test_mixed_drawing_moves_with_project_and_changed_content_is_rejected(tmp_path):
    import pytest
    from models.project import BundleSettings, OrderItem
    from storage.results import inputs, read_mixed, seal

    source = Path(__file__).parent / "fixtures" / "l_shape.dxf"
    bundle = BundleSettings(mode="dxf_bounds", dxf_source=str(source))
    project = Project(order=[OrderItem("DXF", 1, bundle)])
    project.results["mixed"] = seal(inputs(project, mixed=True), {
        "pallets": [[[0, 0, 0, 144, False, True, True]]], "contacts": [None],
        "number": 1, "layer": 0, "template": [], "reason": "",
    })
    path = save_project(project, tmp_path / "before")
    folder = path.parent.rename(tmp_path / "after")
    restored, _ = load_project(folder / path.name)
    assert read_mixed(restored)[0][0][0].flipped
    Path(restored.order[0].bundle.dxf_source).write_text("changed")
    with pytest.raises(ValueError):
        read_mixed(restored)


def test_damaged_results_leave_project_settings_intact():
    from storage.results import read_truck, seal, truck_key
    import pytest

    project = Project.from_dict(dict(manual_layer=[{}], manual_active=True, results=None, name="Заказ"))
    assert not project.manual_active and project.name == "Заказ"
    project.results["single_v1"] = "source"
    project.results["truck"] = seal(truck_key(project, False), {"boxes": 7})
    project.results["truck"]["data"]["boxes"] = 8
    with pytest.raises(ValueError):
        read_truck(project, False)
