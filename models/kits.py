"""Kit numbers are local to each pallet group. Counts refer to bundles, not boxes."""


def requirements(project):
    groups = {}
    multiple = len({row.group for row in project.order}) > 1
    for i, row in enumerate(project.order):
        if any(type(n) is not int or not 0 <= n <= 1000000 for n in (row.kit, row.per_kit)):
            raise ValueError(f"Проверьте параметры комплекта для {row.name}")
        if row.kit:
            # Maximize the number of whole sets, one bundle per default row.
            key = f"{row.kit} (группа {row.group})" if multiple else row.kit
            groups.setdefault(key, {})[i] = row.per_kit or 1
    return groups


def incomplete(groups, counts):
    """Check kit ratios independently on each pallet."""
    for number, group in groups.items():
        ratios = {divmod(counts[i], unit) for i, unit in group.items()}
        if len(ratios) != 1 or next(iter(ratios))[1]:
            yield number
