"""Signed edge allowance shared by packing and manual editing."""
from math import isfinite


def working_size(length, width, allowance):
    if not isfinite(allowance):
        raise ValueError("Проверьте значение свеса.")
    if allowance < 0 and -2 * allowance >= min(length, width):
        raise ValueError("Отступ должен быть меньше половины меньшей стороны паллеты.")
    return length + 2 * allowance, width + 2 * allowance
