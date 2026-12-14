"""Kit numbers are local to the order. Counts refer to bundles, not boxes."""


def requirements(project):
    groups = {}
    for i, row in enumerate(project.order):
        if any(type(n) is not int or not 0 <= n <= 1000000 for n in (row.kit, row.per_kit)):
            raise ValueError(f"Проверьте параметры комплекта для {row.name}")
        if row.kit:
            unit = row.per_kit or (1 if project.auto_quantity else row.quantity)
            groups.setdefault(row.kit, {})[i] = unit
    return groups


def incomplete(groups, counts):
    """Return IDs whose members are not present in the required proportions."""
    for number, group in groups.items():
        ratios = {divmod(counts[i], unit) for i, unit in group.items()}
        if len(ratios) != 1 or next(iter(ratios))[1]:
            yield number


def restrict_to_kits(groups, available):
    for group in groups.values():
        copies = min(available[i] // unit for i, unit in group.items())
        for i, unit in group.items():
            available[i] = copies * unit
