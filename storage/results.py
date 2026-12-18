"""Portable checksums for independently restorable calculation results."""
from dataclasses import asdict
from hashlib import file_digest, sha256
import json


def digest(*values):
    encoded = json.dumps(values, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


def inputs(project, mixed=False):
    """Paths change on Save As. Identify each drawing by its contents instead."""
    files = {}

    def bundle_data(bundle):
        data = asdict(bundle)
        path = data.pop("dxf_source")
        if bundle.mode != "rectangular":
            if not path:
                raise ValueError("Не задан файл DXF.")
            if path not in files:
                with open(path, "rb") as stream:
                    files[path] = file_digest(stream, "sha256").hexdigest()
            data["geometry"] = files[path]
        return data

    settings = asdict(project.optimization)
    settings.pop("time_limit_seconds")
    # Preserve the input signatures of projects written before layer modes.
    mode = settings.pop("layer_mode")
    loss = settings.pop("allow_capacity_loss")
    extra = () if (mode == "auto" and not loss) else (mode, loss)
    pallet = asdict(project.pallet)
    if pallet["width_overhang_mm"] is None:
        del pallet["width_overhang_mm"]
    if mixed:
        # Only the physical deck is shared with the single-product calculation.
        deck = project.pallet
        limits = {row.group: asdict(project.group_pallet(row.group).limits()) for row in project.order}
        order = [dict(asdict(row), name="", bundle=bundle_data(row.bundle)) for row in project.order]
        return digest((deck.length_mm, deck.width_mm, deck.base_height_mm), limits,
                      settings["minimum_support_percent"], order, project.auto_quantity, *extra)
    return digest(pallet, settings, bundle_data(project.bundle), *extra)


def single_key(project):
    results = project.results
    if project.manual_active:
        layout = [asdict(piece) for piece in project.manual_layer]
        # Preserve checksums of manual projects written before four-way rotation.
        for piece in layout:
            if not piece["half_turned"] and not piece["flipped"]:
                del piece["half_turned"], piece["flipped"]
        if project.manual_levels:
            layout = [layout, [[asdict(p) for p in level] for level in project.manual_levels]]
    else:
        layout = [results.get(k) for k in ("rectangular_variants", "selected_pallet_variant", "pallet_variant_mode")]
    return digest(inputs(project), project.manual_active, layout)


def validate_single(project):
    results = project.results
    if "single_v1" not in results:
        return  # Historical projects had no checksum.
    try:
        if results["single_v1"] == single_key(project):
            return
    except (OSError, ValueError, TypeError):
        pass
    project.manual_active = False
    for key in ("single_v1", "rectangular_variants", "selected_pallet_variant", "pallet_variant_mode"):
        results.pop(key, None)


def seal(key, data):
    return {"version": 1, "data": data, "checksum": digest(key, data)}


def unpack(section, key):
    if isinstance(section, dict) and section.get("version") == 1:
        data = section.get("data")
        if isinstance(data, dict) and section.get("checksum") == digest(key, data):
            return data
    raise ValueError("Результат повреждён или изменились исходные данные.")


def mixed_result(page):
    from dataclasses import astuple
    return seal(page.input_key, {
        "pallets": [[astuple(p) for p in pallet] for pallet in page.pallets],
        "contacts": page.contacts,
        "template": [asdict(piece) for piece in page.template],
        "number": page.shown,
        "layer": page.view.layer_selector.value(),
        "reason": page.reason,
    })


def read_mixed(project):
    from models.mixed_manual import Piece
    from optimization.mixed import Placement

    data = unpack(project.results["mixed"], inputs(project, mixed=True))
    pallets = [[Placement(*p) for p in pallet] for pallet in data["pallets"]]
    template = tuple(Piece(**p) for p in data["template"])
    contacts = [tuple(c) if c else None for c in data["contacts"]]
    if (not 1 <= data["number"] <= len(pallets) or len(contacts) != len(pallets)
            or not all(pallets) or any(not 0 <= p.item < len(project.order)
                                       for pallet in [*pallets, template] for p in pallet)):
        raise ValueError("Некорректная ссылка в сборном грузе.")
    return pallets, template, contacts, data


def truck_key(project, mixed):
    if mixed:
        source = project.results["mixed"]["checksum"]
    else:
        source = (project.results["single_v1"], project.box_quantity)
    settings = asdict(project.truck)
    if settings["gap_mm"] == 0:  # Keep signatures of pre-gap projects valid.
        del settings["gap_mm"]
    return digest(mixed, source, settings)


def capture(window):
    project, page, mixed, truck = window.project, window.pallet_page, window.mixed_page, window.truck_page
    results = project.results
    results.pop("mixed", None)
    results.pop("truck", None)
    if mixed.pallets:
        results["mixed"] = mixed_result(mixed)
    results["view"] = dict(tab=window.tabs.currentIndex(), mixed=truck.mixed_source,
                           preview=page.order_selector.currentIndex(), layer=page.viewport.layer_selector.value())
    if truck.result is not None:
        results["truck"] = seal(truck_key(project, truck.mixed_source), asdict(truck.result))


def read_truck(project, mixed):
    from optimization.rectangular import RectPlacement
    from optimization.truck import TruckLayout

    data = unpack(project.results["truck"], truck_key(project, mixed))
    places = tuple(RectPlacement(**p) for p in data["placements"])
    numbers = tuple(data["numbers"])
    return TruckLayout(**dict(data, placements=places, numbers=numbers))
