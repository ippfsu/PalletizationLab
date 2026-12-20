from models.project import Project


def test_project_round_trip():
    original = Project(name="Тестовый проект")
    original.pallet.length_mm = 1100
    original.bundle.boxes_per_bundle = 24
    restored = Project.from_dict(original.to_dict())
    assert restored.name == "Тестовый проект"
    assert restored.pallet.length_mm == 1100
    assert restored.bundle.bundle_height_mm == 240


def test_default_project_values():
    project = Project()
    assert project.pallet.length_mm == 1200
    assert project.pallet.width_mm == 800
    assert project.optimization.minimum_support_percent == 95


def test_dxf_candidate_selection_is_persisted():
    project = Project()
    project.bundle.dxf_source = "geometry/sample.dxf"
    project.bundle.dxf_candidate_index = 2
    restored = Project.from_dict(project.to_dict())
    assert restored.bundle.dxf_candidate_index == 2
    assert restored.bundle.dxf_source == "geometry/sample.dxf"


def test_optimization_objective_is_persisted():
    project = Project()
    project.optimization.objective = "max_density"
    restored = Project.from_dict(project.to_dict())
    assert restored.optimization.objective == "max_density"


def test_legacy_overhang_fields_migrate_to_zero_mm_limit():
    from models.project import Project
    project = Project.from_dict({"pallet": {
        "length_mm": 1200, "width_mm": 800,
        "overhang_warning_mm": 35, "max_overhang_percent": 10,
    }})
    assert project.pallet.max_overhang_mm == 0
    assert "overhang_warning_mm" not in project.to_dict()["pallet"]
    assert "max_overhang_percent" not in project.to_dict()["pallet"]
