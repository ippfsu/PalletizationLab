from pathlib import Path

from PIL import Image


def test_windows_icon_sizes_and_transparency():
    path = Path(__file__).resolve().parents[1] / "resources" / "icons" / "pallet.ico"
    with Image.open(path) as icon:
        for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
            frame = icon.ico.getimage((size, size))
            assert frame.size == (size, size)
            assert frame.getchannel("A").getextrema() == (0, 255)
