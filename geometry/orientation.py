"""Plan view of a flat bundle after a physical flip and a quarter turn."""
from shapely import affinity


def orient(profile, angle, flipped=False):
    # X flip reverses Y. A Y flip is equivalent to X flip followed by 180°.
    if flipped:
        profile = affinity.scale(profile, yfact=-1, origin=(0, 0))
    if angle:
        profile = affinity.rotate(profile, angle, origin=(0, 0))
    x, y, _, _ = profile.bounds
    return affinity.translate(profile, -x, -y)
