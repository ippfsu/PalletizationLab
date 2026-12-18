"""Print styles. One logical unit is 0.1 mm, independent of screen DPI."""
from PySide6.QtGui import QFont

INK = "#162e40"
MUTED = "#40586a"
ACCENT = "#11665f"
RULE = "#9eafb8"
HEADER = "#dce9ec"
STRIPE = "#f3f6f7"


def font(points=10, bold=False):
    face = QFont()
    face.setFamilies(["Segoe UI", "DejaVu Sans", "Arial"])
    face.setPixelSize(round(points * 254 / 72))
    face.setBold(bold)
    face.setHintingPreference(QFont.PreferNoHinting)
    return face
