"""Portable project storage. Projects are kept beside the application."""
from __future__ import annotations

import filecmp
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from models.project import Project


def application_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def projects_root() -> Path:
    return application_root() / "Projects"


def ensure_projects_root() -> Path:
    root = projects_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise OSError(
            f"Нет доступа на запись в папку проектов:\n{root}\n\n"
            "Переместите приложение в доступную для записи папку."
        ) from exc
    return root


def save_project(project: Project, target_dir: str | Path, dxf_path: str | None = None) -> Path:
    folder = Path(target_dir)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder_probe = folder / ".write_test"
        folder_probe.write_text("ok", encoding="utf-8")
        folder_probe.unlink()
    except OSError as exc:
        raise OSError(f"Нет доступа на запись в папку проекта: {folder}") from exc

    data = project.to_dict()
    if dxf_path:
        source = Path(dxf_path)
        if not source.is_file():
            raise FileNotFoundError(f"DXF-файл не найден: {source}")
        geometry_dir = folder / "geometry"
        geometry_dir.mkdir(exist_ok=True)
        destination = geometry_dir / source.name
        suffix = 1
        while destination.exists() and not filecmp.cmp(source, destination, shallow=False):
            destination = geometry_dir / f"{source.stem}_{suffix}{source.suffix}"
            suffix += 1
        if not destination.exists():
            shutil.copy2(source, destination)
        data["bundle"]["dxf_source"] = (Path("geometry") / destination.name).as_posix()

    output = folder / "project.json"
    temp = folder / "project.json.tmp"
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(output)
    return output


def load_project(json_path: str | Path) -> tuple[Project, Path]:
    path = Path(json_path).resolve()
    with path.open("r", encoding="utf-8") as stream:
        data: dict[str, Any] = json.load(stream)
    project = Project.from_dict(data)
    source = project.bundle.dxf_source
    if source:
        candidate = Path(source)
        if not candidate.is_absolute():
            candidate = path.parent / candidate
        project.bundle.dxf_source = str(candidate.resolve())
    return project, path.parent
