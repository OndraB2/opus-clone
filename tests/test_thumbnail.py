from pathlib import Path

from PIL import Image

from clipper.config import ClientConfig
from clipper.explainer.thumbnail import H, MAX_BYTES, W, compose_thumbnail

ROOT = Path(__file__).resolve().parents[1]


def _cfg(font: str, logo: str | None, color: str) -> ClientConfig:
    return ClientConfig(name="t", color=color, explainer={"thumbnail": {
        "font": ROOT / "assets/brand/fonts" / font, "logo": ROOT / logo if logo else None}})


def test_compose_thumbnail_sizes(tmp_path: Path):
    cfg = _cfg("Montserrat.ttf", "assets/brand/logo_mark_transparent.png", "#FFD400")
    bg = Image.new("RGB", (1920, 1080), "#3366aa")
    for text in ["$9 BILLION LIE", "THE GENIUS WHO FOOLED EVERY SINGLE INVESTOR"]:
        out = compose_thumbnail(cfg, bg, text, "LIE", tmp_path / "t.jpg")
        img = Image.open(out)
        assert img.size == (W, H)
        assert out.stat().st_size <= MAX_BYTES


def test_compose_thumbnail_without_background(tmp_path: Path):
    out = compose_thumbnail(_cfg("Cinzel.ttf", None, "#E8C27A"), None, "The Emperor's Diary", "Diary", tmp_path / "t.jpg")
    assert Image.open(out).size == (W, H)


def test_compose_cover_fits_profile_grid(tmp_path: Path):
    from clipper.explainer.thumbnail import CH, CW, _accent_word, compose_cover

    cfg = _cfg("Montserrat.ttf", "assets/brand/logo_mark_transparent.png", "#FFD400")
    out = compose_cover(cfg, Image.new("RGB", (1920, 1080), "#884422"),
                        "If AI Can Clone Any App, Why Isn't Software Dying?", tmp_path / "c.jpg")
    assert Image.open(out).size == (CW, CH)
    assert _accent_word("THE $9 BILLION LIE") == "$9"
    assert _accent_word("WHY SMART CEOS AVOID BETS") == "SMART"
