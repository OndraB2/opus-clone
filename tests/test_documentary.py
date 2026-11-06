"""Wiki dokumenty: fotky z Commons, karty kapitol, popisky jmen, kontrola záběrů (bez sítě)."""

import subprocess
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def _cfg():
    from clipper.config import ClientConfig, ExplainerConfig, ThumbnailConfig
    return ClientConfig(name="x", explainer=ExplainerConfig(thumbnail=ThumbnailConfig(
        font=ROOT / "assets/brand/fonts/Montserrat.ttf", logo=None)))


def _ii(lic, width=2000, mime="image/jpeg", artist="<a href='x'>Jane Doe</a>"):
    return [{"thumburl": "https://upload.example/thumb.jpg", "thumbwidth": 1920, "thumbheight": 1280,
             "url": "https://upload.example/full.jpg", "width": width, "height": 1300, "mime": mime,
             "extmetadata": {"LicenseShortName": {"value": lic}, "Artist": {"value": artist},
                             "ImageDescription": {"value": "<p>Holmes at <b>TechCrunch</b> 2014</p>"}}}]


def test_article_photos_keeps_only_free_commons_images(monkeypatch):
    from clipper.explainer import commons

    def fake_get(url, params):
        if url == commons.WIKI_API:
            return {"query": {"pages": [{"images": [{"title": t} for t in [
                "File:Holmes 2014.jpg", "File:Theranos Logo.png", "File:Chart.svg", "File:Fairuse poster.jpg",
                "File:NC photo.jpg", "File:Tiny.jpg", "File:Building.jpg"]]}]}}
        return {"query": {"pages": [
            {"title": "File:Holmes 2014.jpg", "imageinfo": _ii("CC BY-SA 4.0")},
            {"title": "File:Fairuse poster.jpg", "missing": True},  # jen na en.wikipedii
            {"title": "File:NC photo.jpg", "imageinfo": _ii("All rights reserved")},
            {"title": "File:Tiny.jpg", "imageinfo": _ii("CC0", width=300)},
            {"title": "File:Building.jpg", "imageinfo": _ii("Public domain", artist="")}]}}

    monkeypatch.setattr(commons, "_get", fake_get)
    photos = commons.article_photos("Theranos")
    assert [p.file for p in photos] == ["File:Holmes 2014.jpg", "File:Building.jpg"]
    assert [p.id for p in photos] == ["P1", "P2"]
    assert photos[0].description == "Holmes at TechCrunch 2014" and photos[0].author == "Jane Doe"
    assert photos[0].credit == ("“Holmes 2014” – Jane Doe – CC BY-SA 4.0 – "
                                "https://commons.wikimedia.org/wiki/File%3AHolmes_2014.jpg")
    assert photos[1].author == "Unknown author"
    assert "[P1] Holmes 2014.jpg – Holmes at TechCrunch 2014 (landscape)" in commons.prompt_list(photos)


def test_stills_map_ids_and_limit_reuse(monkeypatch, tmp_path):
    from clipper.explainer import commons, longform
    from clipper.explainer.scripts import Line

    p = commons.Photo(id="P1", file="File:A.jpg", description="a", url="u", width=1, height=1,
                      author="X", license="CC0")
    monkeypatch.setattr(commons, "download", lambda photo: tmp_path / "a.jpg")
    lines = [Line(text=str(i), broll=[], photo=ph) for i, ph in enumerate(["P1", "p1", "", "P9", "P1"])]
    out = longform._stills(lines, [p])
    assert [bool(x) for x in out] == [True, True, False, False, False]  # třetí použití P1 už ne
    assert out[0][1] == p.credit


def test_still_segment_portrait_photo_in_landscape(tmp_path):
    from clipper.download import probe
    from clipper.explainer.broll import Shot
    from clipper.explainer.compose import _segment

    img = tmp_path / "p.jpg"
    Image.new("RGB", (300, 600), (200, 30, 30)).save(img)
    out = tmp_path / "seg.mp4"
    _segment(Shot(img, 0, 2, credit="c", still=True), 60, 320, 180, out, pan=1)
    assert abs(probe(out)["duration"] - 2) < 0.1
    frame = tmp_path / "f.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out), "-frames:v", "1", str(frame)], check=True)
    center = Image.open(frame).convert("RGB").getpixel((160, 90))
    assert center[0] > 150 and center[1] < 90  # fotka uprostřed celá (červená), ne ořízlá


def test_overlays_priority_chapter_graphic_lower_third(tmp_path):
    from clipper.explainer.produce import _overlays

    g = {"kind": "counter", "items": [{"label": "x", "value": 5}]}
    times = [(0, 4), (4, 8), (8, 12), (12, 20)]
    ov = _overlays(_cfg(), [g, None, g, None], [(0, "Start")], [None, {"name": "A"}, {"name": "B"}, {"name": "C"}],
                   times, 20, 320, 180, "#FFD400", tmp_path, skip_first=False)
    kinds = [(o[3], round(o[1], 2)) for o in ov]
    # grafika u věty 0 by se překrývala s kartou kapitoly → pryč; popisek A se zkrátí před grafikou,
    # popisek B by ležel přes grafiku → pryč
    assert kinds == [("chapter", 0), ("lower", 4.3), ("graphic", 8.15), ("lower", 12.3)]
    assert round(ov[1][2], 2) == 7.85
    assert all(len(list(Path(o[0]).parent.glob("f_*.png"))) == 30 for o in ov)


def test_verify_prefers_ranked_and_avoids_rejected(monkeypatch):
    from clipper import claude
    from clipper.explainer import verify
    from clipper.explainer.broll import Stock

    def st(uid):
        return Stock(uid, 10, 1080, 1920, "u", "user", "Pixabay", thumb=f"https://t/{uid}.jpg")

    monkeypatch.setattr(verify, "_thumb_b64", lambda url: "AAAA")
    seen = {}

    def fake_parse(system, content, schema, **kw):
        seen["content"], seen["kw"] = content, kw
        return verify.Picks(picks=[verify.Pick(sentence=0, ranking=["0b", "0a", "1a"]),
                                   verify.Pick(sentence=1, ranking=[])])

    monkeypatch.setattr(claude, "parse", fake_parse)
    out = verify.choose([(0, "Robots in a warehouse", [st("a"), st("b")]), (1, "A general", [st("c"), st("d")])],
                        "claude-haiku-5-5")
    assert [c.uid for c in out[0]] == ["b", "a"]  # „1a“ patří k jiné větě → ignorovat
    assert out[1] == []
    assert seen["kw"]["model"] == "claude-haiku-5-5" and seen["kw"]["effort"] == "low"
    assert sum(1 for b in seen["content"] if b["type"] == "image") == 4
