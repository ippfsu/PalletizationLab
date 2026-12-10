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
