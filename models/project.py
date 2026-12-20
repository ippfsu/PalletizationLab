"""Serializable project data models for Palletization Lab."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any
import uuid

from models.manual_layer import ManualPlacement


@dataclass
class PalletSettings:
    length_mm: float = 1200.0
    width_mm: float = 800.0
    base_height_mm: float = 144.0
    max_total_height_mm: float = 1800.0
    max_overhang_mm: float = 0.0
    width_overhang_mm: float | None = None  # None links both axes

    @property
    def overhang_y(self):
        return self.max_overhang_mm if self.width_overhang_mm is None else self.width_overhang_mm

    def limits(self):
        return GroupLimits(self.max_total_height_mm, self.max_overhang_mm, self.width_overhang_mm)


@dataclass(frozen=True)
class GroupLimits:
    max_total_height_mm: float
    max_overhang_mm: float
    width_overhang_mm: float | None = None


@dataclass
class BundleSettings:
    mode: str = "rectangular"
    box_length_mm: float = 400.0
    box_width_mm: float = 300.0
    single_box_height_mm: float = 10.0
    boxes_per_bundle: int = 20
    dxf_source: str | None = None
    mirror_enabled: bool = True
    dxf_candidate_index: int = 0

    @property
    def bundle_height_mm(self) -> float:
        return self.height_for()

    def height_for(self, short_boxes=0):
        return self.single_box_height_mm * (short_boxes or self.boxes_per_bundle)


@dataclass
class OrderItem:
    name: str
    quantity: int
    bundle: BundleSettings
    kit: int = 0
    per_kit: int = 0
    group: int = 1
    box_quantity: int = 0

    def set_boxes(self, boxes):
        size = self.bundle.boxes_per_bundle
        self.box_quantity = boxes
        self.quantity = (boxes + size - 1) // size

    def boxes_for(self, bundles, auto=False):
        size = self.bundle.boxes_per_bundle
        # The short bundle is the last one ordered, even across pallets.
        if self.box_quantity and not auto and bundles >= self.quantity:
            return self.box_quantity + (bundles - self.quantity) * size
        return bundles * size


@dataclass
class TruckSettings:
    length_mm: float = 13600.0
    width_mm: float = 2450.0
    height_mm: float = 2700.0
    pallet_count: int = 33
    gap_mm: float = 0.0


@dataclass
class OptimizationSettings:
    alternate_layers: bool = True
    minimum_support_percent: float = 95.0
    time_limit_seconds: int = 60
    random_seed: int = 42
    objective: str = "max_boxes"
    layer_mode: str = "auto"
    allow_capacity_loss: bool = False


@dataclass
class Project:
    schema_version: int = 1
    project_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = "Новый проект"
    pallet: PalletSettings = field(default_factory=PalletSettings)
    bundle: BundleSettings = field(default_factory=BundleSettings)
    truck: TruckSettings = field(default_factory=TruckSettings)
    optimization: OptimizationSettings = field(default_factory=OptimizationSettings)
    results: dict[str, Any] = field(default_factory=dict)
    manual_layer: list[ManualPlacement] = field(default_factory=list)
    manual_active: bool = False
    manual_levels: list[list[ManualPlacement]] = field(default_factory=list)

    order: list[OrderItem] = field(default_factory=list)
    auto_quantity: bool = False
    box_quantity: int = 0  # zero means fill one truck

    group_limits: dict[str, GroupLimits] = field(default_factory=dict)

    def group_pallet(self, group):
        limits = self.group_limits.get(str(group))
        return replace(self.pallet, **asdict(limits)) if limits else self.pallet

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Project":
        try:
            manual = [ManualPlacement(**item) for item in data.get("manual_layer", [])]
            levels = [[ManualPlacement(**piece) for piece in level]
                      for level in data.get("manual_levels", [])]
            if levels and (levels[0] != manual or not all(levels)):
                raise ValueError("Повреждены ручные уровни.")
        except (TypeError, ValueError, OverflowError):
            manual, levels = [], []
        return cls(
            schema_version=int(data.get("schema_version", 1)),
            project_id=str(data.get("project_id") or uuid.uuid4()),
            name=str(data.get("name", "Новый проект")),
            pallet=PalletSettings(**{
                **{k: v for k, v in data.get("pallet", {}).items()
                   if k not in {"overhang_warning_mm", "max_overhang_percent"}},
                "max_overhang_mm": data.get("pallet", {}).get("max_overhang_mm", 0.0),
            }),
            bundle=BundleSettings(**data.get("bundle", {})),
            truck=TruckSettings(**data.get("truck", {})),
            optimization=OptimizationSettings(**data.get("optimization", {})),
            results=data["results"] if isinstance(data.get("results"), dict) else {},
            manual_layer=manual,
            manual_levels=levels,
            order=[OrderItem(row["name"], row["quantity"], BundleSettings(**row["bundle"]),
                             row.get("kit", 0), row.get("per_kit", 0),
                             row.get("group", 1), row.get("box_quantity", 0))
                   for row in data.get("order", [])],
            box_quantity=int(data.get("box_quantity") or 0),
            group_limits={str(k): GroupLimits(**v) for k, v in data.get("group_limits", {}).items()},
            auto_quantity=data.get("auto_quantity", False),
            manual_active=bool(manual) and data.get("manual_active") is True,
        )
