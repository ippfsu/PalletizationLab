from visualization.viewport import _caption_font


def test_caption_prefers_windows_fonts_with_cyrillic(tmp_path, monkeypatch):
    monkeypatch.setenv("WINDIR", str(tmp_path))
    fonts = tmp_path / "Fonts"
    fonts.mkdir()
    (fonts / "segoeui.ttf").touch()
    assert _caption_font() == str(fonts / "segoeui.ttf")
    (fonts / "arial.ttf").touch()
    assert _caption_font() == str(fonts / "arial.ttf")
