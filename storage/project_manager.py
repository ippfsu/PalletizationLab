"""Portable project storage. Projects are kept beside the application."""
from __future__ import annotations

from dataclasses import replace
import filecmp
import json
import shutil
import sys
from tempfile import NamedTemporaryFile
from pathlib import Path
from typing import Any

from models.project import Project
from storage.results import validate_single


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
        with NamedTemporaryFile(dir=root):
            pass
    except OSError as exc:
        raise OSError(
            f"Нет доступа на запись в папку проектов:\n{root}\n\n"
            "Переместите приложение в доступную для записи папку."
        ) from exc
    return root


def save_project(project: Project, target_dir: str | Path, dxf_path: str | None = None,
                 *, filename: str = "project.json") -> Path:
    if Path(filename).name != filename or Path(filename).suffix.lower() != ".json":
        raise ValueError("Укажите имя файла проекта с расширением .json.")
    folder = Path(target_dir)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=folder):
            pass
    except OSError as exc:
        raise OSError(f"Нет доступа на запись в папку проекта: {folder}") from exc

    # Discard stale calculations in the saved copy without changing the open document.
    project = replace(project, results=project.results.copy())
    validate_single(project)
    data = project.to_dict()
    sources = [(data["bundle"], dxf_path)]
    sources.extend((row["bundle"], row["bundle"]["dxf_source"]) for row in data["order"])
    for bundle, source_path in sources:
        if not source_path:
            continue
        source = Path(source_path)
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
        bundle["dxf_source"] = (Path("geometry") / destination.name).as_posix()

    output = folder / filename
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        temp.replace(output)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return output


def load_project(json_path: str | Path) -> tuple[Project, Path]:
    path = Path(json_path).resolve()
    with path.open("r", encoding="utf-8") as stream:
        data: dict[str, Any] = json.load(stream)
    project = Project.from_dict(data)
    for bundle in [project.bundle, *(row.bundle for row in project.order)]:
        source = bundle.dxf_source
        if not source:
            continue
        candidate = Path(source)
        if not candidate.is_absolute():
            candidate = path.parent / candidate
        bundle.dxf_source = str(candidate.resolve())
    validate_single(project)
    return project, path.parent
