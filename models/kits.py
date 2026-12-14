"""Kit numbers are local to the order. Counts refer to bundles, not boxes."""


def requirements(project):
    groups = {}
    for i, row in enumerate(project.order):
        if any(type(n) is not int or not 0 <= n <= 1000000 for n in (row.kit, row.per_kit)):
            raise ValueError(f"Проверьте параметры комплекта для {row.name}")
        if row.kit:
            groups.setdefault(row.kit, {})[i] = row.per_kit
    # Zero throughout means flexible quantities. A numeric ratio needs a unit
    # for every member, including rows left at the default.
    for group in groups.values():
        if any(group.values()):
            for i in group:
                group[i] = group[i] or 1
    return groups


def incomplete(groups, counts):
    """Only explicit ratios impose a fixed count on each pallet."""
    for number, group in groups.items():
        if not any(group.values()):
            continue
        ratios = {divmod(counts[i], unit) for i, unit in group.items()}
        if len(ratios) != 1 or next(iter(ratios))[1]:
            yield number
