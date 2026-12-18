"""Signed edge allowance shared by packing and manual editing."""
from math import isfinite


def working_size(length, width, allowance, allowance_y=None):
    if allowance_y is None:
        allowance_y = allowance
    if not isfinite(allowance) or not isfinite(allowance_y):
        raise ValueError("Проверьте значение свеса.")
    if -2 * allowance >= length or -2 * allowance_y >= width:
        raise ValueError("Отступ должен быть меньше половины соответствующей стороны паллеты.")
    return length + 2 * allowance, width + 2 * allowance_y
