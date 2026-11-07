import io
import json
import zipfile
from collections import Counter
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from clipper import experiments

CSV = """Content,Video title,Video publish time,Views,Stayed to watch (%),Average percentage viewed (%)
Total,,,"12,345",,
abcdefghij1,One,"Nov 1, 2026","1,200",71.5,88.2
abcdefghij2,Two,"Nov 1, 2026",300,48.0,61.0
zzzzzzzzzzz,Someone else,"Nov 1, 2026",5,10,10
"""


def test_rotation_is_balanced():
    out = experiments.rotation(["a", "b", "c"], 9)
    assert Counter(out) == {"a": 3, "b": 3, "c": 3}
    assert experiments.rotation([], 5) == []
    assert len(experiments.rotation(["a", "b"], 3)) == 3


def test_parse_export_csv_and_zip():
    rows = experiments.parse_export(CSV.encode("utf-8-sig"), "Table data.csv")
    assert [r["youtube_id"] for r in rows] == ["abcdefghij1", "abcdefghij2", "zzzzzzzzzzz"]  # bez „Total“
    assert rows[0] == {"youtube_id": "abcdefghij1", "views": 1200, "stayed_pct": 71.5, "avg_pct": 88.2}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Chart data.csv", "Date,Views\n2026-11-01,5\n")
        z.writestr("Table data.csv", CSV)
    assert experiments.parse_export(buf.getvalue(), "export.zip") == rows


def test_parse_export_czech_numbers():
    csv = "Obsah,Název videa,Zhlédnutí,Průměrné procento zhlédnutí (%)\nabcdefghij1,A,1 234,\"72,5\"\n"
    assert experiments.parse_export(csv.encode(), "t.csv") == [
        {"youtube_id": "abcdefghij1", "views": 1234, "avg_pct": 72.5, "stayed_pct": None}]
    with pytest.raises(ValueError):
        experiments.parse_export(b"Date,Views\n2026-11-01,5\n", "t.csv")


def test_write_scripts_assigns_hooks_in_prompt(monkeypatch):
    from clipper import claude
    from clipper.config import ClientConfig, ExperimentsConfig, ExplainerConfig
    from clipper.explainer.scripts import Line, Script, ScriptPlan, write_scripts
    from clipper.transcribe import Segment, Transcript

    seen = {}

    def fake_parse(system, user, model, **kw):
        seen["user"] = user
        return ScriptPlan(scripts=[Script(angle=f"a{i}", title="t", lines=[Line(text="x", broll=["y"])],
                                          description="d", hashtags=[], source_ts=0, score=80,
                                          hook_style="wrong") for i in range(4)])

    monkeypatch.setattr(claude, "parse", fake_parse)
    cfg = ClientConfig(name="x", explainer=ExplainerConfig(
        shorts_per_episode=2, experiments=ExperimentsConfig(hook=["question", "number"])))
    t = Transcript(words=[], segments=[Segment(text="hello", s=0, e=1)])
    out = write_scripts(t, cfg, "Ep", [])
    assert "Hook experiment" in seen["user"]
    assert Counter(s.hook_style for s in out) == {"question": 2, "number": 2}  # přepíše hodnotu od Claude
    for i, s in enumerate(out, 1):
        assert f"{i}. {s.hook_style}:" in seen["user"]


def _seed_published(tmp_path):
    from clipper.db import Clip, ClipKind, ClipStatus, Post, PostStatus, Video, VideoStatus, session, utcnow
    (tmp_path / "config" / "clients").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "clients" / "ch.yaml").write_text(
        'mode: explainer\ncolor: "#FFD400"\nexplainer: {experiments: {hook: [question, number]}}\n')
    old = utcnow() - timedelta(days=5)
    with session() as s:
        s.add(Video(id="v", client="ch", source="x", title="Zdroj", status=VideoStatus.DONE))
        for i, (hook, yt) in enumerate([("question", "abcdefghij1"), ("number", "abcdefghij2"),
                                        ("number", "abcdefghij3")], 1):
            s.add(Clip(id=i, video_id="v", idx=i, kind=ClipKind.SHORT, start=0, end=50, title=f"K{i}",
                       status=ClipStatus.PUBLISHED, payload_json=json.dumps({"exp": {"hook": hook}})))
            when = utcnow() if yt.endswith("3") else old  # třetí je čerstvý → nepočítá se
            s.add(Post(clip_id=i, client="ch", scheduled_at=when, status=PostStatus.PUBLISHED,
                       response=json.dumps({"results": [{"platform": "youtube", "platform_post_id": yt}]})))
        s.commit()


def test_import_and_report(tmp_path):
    _seed_published(tmp_path)
    rows = experiments.parse_export(CSV.encode(), "t.csv") + [
        {"youtube_id": "abcdefghij3", "views": 9999, "stayed_pct": 99.0, "avg_pct": 99.0}]
    assert experiments.import_stats(rows) == (3, 4)
    [rep] = experiments.report()
    assert (rep.client, rep.key, rep.metric, rep.enough) == ("ch", "hook", "stayed", False)
    q, n = rep.rows
    assert (q.variant, q.published, q.with_data, q.views, q.stayed, q.leader) == ("question", 1, 1, 1200, 71.5, True)
    assert (n.variant, n.published, n.with_data, n.views, n.leader) == ("number", 2, 1, 300, False)
    assert (q.waiting, n.waiting) == (0, 1)  # třetí short je čerstvý → čeká


def test_experiments_page_and_upload(tmp_path):
    _seed_published(tmp_path)
    from clipper.web.app import app
    client = TestClient(app)
    assert "Nahrát statistiky" in client.get("/experimenty").text
    r = client.post("/experimenty/import", files={"soubor": ("Table data.csv", CSV.encode(), "text/csv")})
    assert r.status_code == 200 and "z toho 2 našich" in r.text
    assert "zatím vede" in r.text and "1 200" in r.text
    r = client.post("/experimenty/import", files={"soubor": ("x.csv", b"Date,Views\n1,2\n", "text/csv")})
    assert "Import se nepovedl" in r.text


def test_parse_export_real_czech_studio_header():
    csv = ("Obsah,Název videa,Čas zveřejnění videa,Délka,Průměrná doba sledování,Průměrná míra sledování (%),"
           "Zůstali a sledovali (%),Zhlédnutí,Doba sledování (hodin),Odběratelé,Zobrazení miniatury,"
           "Míra prokliku miniatur (%)\n"
           "Celkem,,,,0:00:29,51.89,44.93,624,2.3463,1,224,0.45\n"
           'duqySkMGMos,Why a 50-Person SpaceX Was Destined to Beat Giants #shorts,"Nov 6, 2026",52,0:00:33,'
           "63.47,56.03,135,0.6183,1,7,0\n")
    assert experiments.parse_export(csv.encode(), "Table data.csv") == [
        {"youtube_id": "duqySkMGMos", "views": 135, "avg_pct": 63.47, "stayed_pct": 56.03}]
