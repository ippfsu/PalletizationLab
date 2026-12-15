"""DXF to validated 2D polygon geometry.

The importer deliberately does not guess which closed internal entities are
folding/helper geometry. Closed nested loops are interpreted as holes. The UI
shows the detected candidates and diagnostics before the user accepts one.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import ezdxf
from ezdxf import units
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path
from shapely import normalize
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import nearest_points, polygonize_full, unary_union
from shapely.validation import explain_validity

SUPPORTED_TYPES = {"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "SPLINE", "ELLIPSE"}


class DxfImportError(ValueError):
    """Raised when a DXF cannot provide any usable closed contour."""


@dataclass
class DxfCandidate:
    """One selectable external contour in millimetre coordinates."""

    geometry: Polygon
    area_mm2: float
    bounds_mm: tuple[float, float, float, float]
    source_index: int

    @property
    def length_mm(self) -> float:
        return self.bounds_mm[2] - self.bounds_mm[0]

    @property
    def width_mm(self) -> float:
        return self.bounds_mm[3] - self.bounds_mm[1]

    @property
    def holes_count(self) -> int:
        return len(self.geometry.interiors)

    def to_dict(self) -> dict:
        """JSON-friendly polygon representation, useful for later stages."""
        return {
            "exterior": [[float(x), float(y)] for x, y in self.geometry.exterior.coords],
            "holes": [
                [[float(x), float(y)] for x, y in ring.coords]
                for ring in self.geometry.interiors
            ],
            "area_mm2": float(self.area_mm2),
            "bounds_mm": [float(v) for v in self.bounds_mm],
        }


@dataclass
class DxfImportResult:
    source_path: str
    candidates: list[DxfCandidate]
    warnings: list[str] = field(default_factory=list)
    entity_count: int = 0
    ignored_entity_count: int = 0
    units_code: int = 0
    unit_scale_to_mm: float = 1.0
    snapped_endpoint_joins: int = 0
    unresolved_endpoint_count: int = 0
    dangle_length_mm: float = 0.0
    preferred_index: int = 0


def _unit_scale(doc) -> tuple[float, list[str]]:
    code = int(doc.header.get("$INSUNITS", 0) or 0)
    if code == 0:
        return 1.0, ["В DXF не указаны единицы измерения; файл интерпретирован как миллиметры (1:1)."]
    try:
        return float(units.conversion_factor(code, units.MM)), []
    except (ValueError, TypeError):
        return 1.0, [
            f"Неизвестный код единиц DXF ({code}); файл интерпретирован как миллиметры (1:1)."
        ]


def _entity_path(entity, flatten_distance: float):
    """Return a flattened ezdxf path; unsupported/broken entities are skipped."""
    try:
        return make_path(entity).flattening(distance=flatten_distance)
    except Exception as exc:  # malformed individual entity should not crash whole import
        raise DxfImportError(
            f"Не удалось обработать сущность {entity.dxftype()}: {exc}"
        ) from exc


def _cluster_open_endpoints(paths: list[tuple[list[tuple[float, float]], bool]], tolerance: float):
    """Snap endpoints of different open paths when their distance <= tolerance."""
    endpoints: list[tuple[int, int, float, float]] = []
    for path_index, (coords, closed) in enumerate(paths):
        if not closed and len(coords) >= 2:
            endpoints.append((path_index, 0, coords[0][0], coords[0][1]))
            endpoints.append((path_index, -1, coords[-1][0], coords[-1][1]))

    parent = list(range(len(endpoints)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    if tolerance > 0:
        buckets: dict[tuple[int, int], list[int]] = {}
        for i, (path_i, _side_i, x, y) in enumerate(endpoints):
            cell = (int(x // tolerance), int(y // tolerance))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j in buckets.get((cell[0] + dx, cell[1] + dy), []):
                        path_j, _side_j, xj, yj = endpoints[j]
                        if path_i != path_j and (x - xj) ** 2 + (y - yj) ** 2 <= tolerance**2:
                            union(i, j)
            buckets.setdefault(cell, []).append(i)

    groups: dict[int, list[int]] = {}
    for i in range(len(endpoints)):
        groups.setdefault(find(i), []).append(i)

    replacements: dict[tuple[int, int], tuple[float, float]] = {}
    joins = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        xs = [endpoints[i][2] for i in members]
        ys = [endpoints[i][3] for i in members]
        point = (sum(xs) / len(xs), sum(ys) / len(ys))
        joins += len(members) - 1
        for i in members:
            path_index, side, _x, _y = endpoints[i]
            replacements[(path_index, side)] = point

    # Also connect an endpoint to the middle of another entity when it is
    # within tolerance (a common DXF export pattern).
    path_lines = []
    for coords, _closed in paths:
        try:
            path_lines.append(LineString(coords))
        except Exception:
            path_lines.append(None)
    for path_index, (coords, closed) in enumerate(paths):
        if closed or len(coords) < 2:
            continue
        for side, endpoint in ((0, coords[0]), (-1, coords[-1])):
            key = (path_index, side)
            if key in replacements:
                continue
            point = Point(endpoint)
            nearest = None
            nearest_distance = float("inf")
            for other_index, other_line in enumerate(path_lines):
                if other_index == path_index or other_line is None:
                    continue
                distance = point.distance(other_line)
                if distance < nearest_distance:
                    nearest_distance = distance
                    nearest = other_line
            if nearest is not None and nearest_distance <= tolerance + 1e-8:
                snapped_point = nearest_points(point, nearest)[1]
                replacements[key] = (float(snapped_point.x), float(snapped_point.y))
                joins += 1

    adjusted = []
    for path_index, (coords, closed) in enumerate(paths):
        updated = list(coords)
        if not closed and len(updated) >= 2:
            updated[0] = replacements.get((path_index, 0), updated[0])
            updated[-1] = replacements.get((path_index, -1), updated[-1])
        adjusted.append((updated, closed))

    return adjusted, joins, 0


def _count_unconnected_endpoints(paths: list[tuple[list[tuple[float, float]], bool]], tolerance: float) -> int:
    """Count open endpoints farther than tolerance from every other entity.

    This checks against whole paths, not only other endpoints, so a line that
    terminates on the middle of a polyline is correctly treated as connected.
    """
    lines = []
    for coords, _closed in paths:
        try:
            lines.append(LineString(coords))
        except Exception:
            lines.append(None)
    count = 0
    for i, (coords, closed) in enumerate(paths):
        if closed or len(coords) < 2:
            continue
        for endpoint in (coords[0], coords[-1]):
            point = Point(endpoint)
            distances = [line.distance(point) for j, line in enumerate(lines) if j != i and line is not None]
            if not distances or min(distances) > tolerance + 1e-8:
                count += 1
    return count


def _polygon_faces_to_candidates(faces: Iterable[Polygon]) -> list[Polygon]:
    """Reassemble faces while preserving nested holes and islands.

    polygonize() returns a hole as its own face as well as an enclosing face
    with an interior ring. The odd/even nesting rule removes hole-filling faces
    but keeps islands nested two levels deep.
    """
    valid_faces = [p for p in faces if isinstance(p, Polygon) and p.area > 1e-8 and p.is_valid]
    if not valid_faces:
        return []

    exterior_shells = [Polygon(face.exterior) for face in valid_faces]
    keep: list[Polygon] = []
    for i, face in enumerate(valid_faces):
        point = face.representative_point()
        depth = 0
        for j, shell in enumerate(exterior_shells):
            if i == j or shell.area <= exterior_shells[i].area + 1e-8:
                continue
            if shell.contains(point):
                depth += 1
        if depth % 2 == 0:
            keep.append(face)

    if not keep:
        return []
    merged = unary_union(keep)
    if isinstance(merged, Polygon):
        parts = [merged]
    elif hasattr(merged, "geoms"):
        parts = [g for g in merged.geoms if isinstance(g, Polygon)]
    else:
        parts = []
    return [p for p in parts if p.area > 1e-8]


def _repeated_outline(paths):
    """Recognize consecutive closed LINE loops without merging shared edges."""
    from geometry.orientation import orient

    odd, edges, loops = set(), [], []
    endpoints = {}
    for coords, _ in paths:
        if len(coords) != 2:
            return None
        ends = [endpoints.setdefault(tuple(round(c, 9) for c in pt), pt) for pt in coords]
        for pt in ends:
            odd.symmetric_difference_update([pt])
        edges.append(LineString(ends))
        if odd:
            continue
        polygons, cuts, dangles, invalid = polygonize_full(edges)
        if len(polygons.geoms) != 1 or any(not item.is_empty for item in (cuts, dangles, invalid)):
            return None
        loops.append(polygons.geoms[0])
        edges = []
    if edges or len(loops) < 2:
        return None
    first = loops[0]
    poses = [orient(first, angle, flip) for angle in range(0, 360, 90) for flip in (False, True)]
    for loop in loops[1:]:
        local = orient(loop, 0)
        if not any(local.hausdorff_distance(p) < 1e-7 for p in poses):
            return None
    if sum(p.area for p in loops) - unary_union(loops).area > 1e-6:
        return None
    return first


_job_files = ContextVar("dxf_job_files", default=None)


@contextmanager
def calculation_files():
    """Use one read-only snapshot per DXF for a single background calculation."""
    token = _job_files.set({})
    try:
        yield
    finally:
        _job_files.reset(token)


def import_dxf(
    filename: str | Path,
    *,
    curve_tolerance_mm: float = 0.1,
    endpoint_tolerance_mm: float = 1.0,
) -> DxfImportResult:
    """Import DXF entities into selectable Shapely polygon candidates.

    Coordinates are converted to millimetres. Curves are flattened with a
    maximum chord-deviation parameter of 0.1 mm by default. Endpoints of
    different open entities are joined only when their gap is <= 1 mm.
    """
    cache = _job_files.get()
    key = (str(filename), curve_tolerance_mm, endpoint_tolerance_mm)
    if cache is not None and key in cache:
        return cache[key]
    result = _read_dxf(filename, curve_tolerance_mm, endpoint_tolerance_mm)
    if cache is not None:
        cache[key] = result
    return result


def _read_dxf(filename, curve_tolerance_mm, endpoint_tolerance_mm):
    path = Path(filename).expanduser().resolve()
    if not path.is_file():
        raise DxfImportError(f"DXF-файл не найден: {path}")
    if not (0 < curve_tolerance_mm <= 0.1) or not (0 <= endpoint_tolerance_mm <= 1.0):
        raise DxfImportError(
            "Допуск аппроксимации должен быть от 0 до 0,1 мм, а допуск соединения концов — от 0 до 1 мм."
        )

    try:
        doc = ezdxf.readfile(path)
        auditor = doc.audit()
    except Exception as exc:
        raise DxfImportError(f"Не удалось прочитать DXF: {exc}") from exc

    warnings: list[str] = []
    if auditor.has_errors:
        warnings.append(f"DXF содержит {len(auditor.errors)} ошибок структуры; проверьте исходный файл.")
    scale, unit_warnings = _unit_scale(doc)
    warnings.extend(unit_warnings)

    paths: list[tuple[list[tuple[float, float]], bool]] = []
    entity_count = 0
    ignored_count = 0
    flatten_source = curve_tolerance_mm / scale

    inserts_only = all(e.dxftype() == "INSERT" for e in doc.modelspace())
    entities = recursive_decompose(doc.modelspace()) if inserts_only else doc.modelspace()
    for entity in entities:
        kind = entity.dxftype()
        if kind not in SUPPORTED_TYPES:
            ignored_count += 1
            continue
        entity_count += 1
        try:
            flattened = list(_entity_path(entity, flatten_source))
        except DxfImportError as exc:
            warnings.append(str(exc))
            continue
        coords3 = [(float(v.x), float(v.y), float(v.z)) for v in flattened]
        if len(coords3) < 2:
            warnings.append(f"Сущность {kind} не содержит достаточного количества точек и пропущена.")
            continue
        z_values = [p[2] * scale for p in coords3]
        if max(z_values) - min(z_values) > curve_tolerance_mm:
            warnings.append(f"Сущность {kind} неплоская по Z и не может быть использована как 2D-контур.")
            continue
        coords = [(x * scale, y * scale) for x, y, _z in coords3]
        closed = bool(getattr(make_path(entity), "is_closed", False))
        if closed and coords[0] != coords[-1]:
            coords.append(coords[0])
        if len(set(coords)) < 2:
            continue
        paths.append((coords, closed))

    if ignored_count:
        warnings.append(f"Пропущено неподдерживаемых сущностей DXF: {ignored_count}.")
    if not paths:
        raise DxfImportError("В DXF не найдено поддерживаемых двумерных геометрических объектов.")

    adjusted, joins, _unused_unresolved = _cluster_open_endpoints(paths, endpoint_tolerance_mm)
    unresolved = _count_unconnected_endpoints(adjusted, endpoint_tolerance_mm)
    linework = []
    for coords, _closed in adjusted:
        try:
            line = LineString(coords)
            if not line.is_empty and line.length > 1e-8:
                linework.append(line)
        except Exception:
            continue
    if not linework:
        raise DxfImportError("Не удалось сформировать линейную геометрию из DXF.")

    merged_lines = unary_union(linework)
    polygons_gc, cuts, dangles, invalid = polygonize_full(merged_lines)
    faces = [g for g in polygons_gc.geoms if isinstance(g, Polygon)]
    candidates_geom = _polygon_faces_to_candidates(faces)

    # Preserve the numbering of existing projects. INSERT-only drawings
    # previously had no importable geometry, so offer the part first there.
    repeated = _repeated_outline(paths) if not ignored_count and len(paths) >= 6 else None
    if repeated is not None and any(repeated.equals_exact(p, 1e-8, normalize=True)
                                    for p in candidates_geom):
        repeated = None
    if repeated is not None:
        warnings.append("Обнаружены повторяющиеся изделия. Для расчёта выберите отдельную пачку.")
        if inserts_only:
            candidates_geom = [repeated]

    if joins:
        warnings.append(
            f"Автоматически соединено концов линий: {joins}. Максимальный допуск соединения — {endpoint_tolerance_mm:g} мм."
        )
    if unresolved:
        warnings.append(
            f"Осталось {unresolved} несоединённых концов открытых сущностей. Проверьте незамкнутые линии."
        )
    dangle_length = float(getattr(dangles, "length", 0.0))
    if dangle_length > 1e-6:
        warnings.append(
            f"Обнаружены незамкнутые/вспомогательные линии общей длиной {dangle_length:.2f} мм. Они не вошли в замкнутые контуры."
        )
    if not faces:
        gap_note = (
            f" Обнаружено несоединённых концов: {unresolved}."
            if unresolved else ""
        )
        raise DxfImportError(
            "Не найдено ни одного замкнутого контура."
            + gap_note
            + " Разрывы более 1 мм автоматически не замыкаются; исправьте исходный DXF в CAD-редакторе."
        )
    if invalid and not invalid.is_empty:
        warnings.append("Часть линейной геометрии образует некорректные контуры; проверьте исходный DXF.")

    candidates: list[DxfCandidate] = []
    ordered = sorted(candidates_geom, key=lambda p: p.area, reverse=True)
    if repeated is not None and not inserts_only:
        ordered.append(repeated)
    for index, geom in enumerate(ordered, start=1):
        if not geom.is_valid:
            warnings.append(f"Кандидат {index} имеет некорректную геометрию: {explain_validity(geom)}")
            continue
        normalized = normalize(geom)
        bounds = tuple(float(v) for v in normalized.bounds)
        candidates.append(
            DxfCandidate(
                geometry=normalized,
                area_mm2=float(normalized.area),
                bounds_mm=bounds,
                source_index=index,
            )
        )

    if not candidates:
        raise DxfImportError("Замкнутые контуры найдены, но ни один не образует корректную полигональную геометрию.")
    if len(candidates) > 1:
        warnings.append(
            f"Найдено несколько отдельных потенциальных внешних контуров ({len(candidates)}). Выберите нужный в предварительном просмотре."
        )
    if any(candidate.holes_count for candidate in candidates):
        warnings.append(
            "Замкнутые внутренние контуры интерпретированы как отверстия/вырезы. Проверьте их назначение в предварительном просмотре."
        )

    return DxfImportResult(
        source_path=str(path),
        candidates=candidates,
        preferred_index=len(candidates)-1 if repeated is not None else 0,
        warnings=warnings,
        entity_count=entity_count,
        ignored_entity_count=ignored_count,
        units_code=int(doc.header.get("$INSUNITS", 0) or 0),
        unit_scale_to_mm=scale,
        snapped_endpoint_joins=joins,
        unresolved_endpoint_count=unresolved,
        dangle_length_mm=dangle_length,
    )
