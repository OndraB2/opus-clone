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
    assert rows[0] == {"youtube_id": "abcdefghij1", "views": 1200, "stayed_pct": 71.5, "avg_pct": 88.2,
                       "title": "One"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Chart data.csv", "Date,Views\n2026-11-01,5\n")
        z.writestr("Table data.csv", CSV)
    assert experiments.parse_export(buf.getvalue(), "export.zip") == rows


def test_parse_export_czech_numbers():
    csv = "Obsah,Název videa,Zhlédnutí,Průměrné procento zhlédnutí (%)\nabcdefghij1,A,1 234,\"72,5\"\n"
    assert experiments.parse_export(csv.encode(), "t.csv") == [
        {"youtube_id": "abcdefghij1", "views": 1234, "avg_pct": 72.5, "stayed_pct": None, "title": "A"}]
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
    out = write_scripts(t, cfg, "Ep", [], recent_titles=["Marcus Aurelius' Listening Rule"])
    assert "Recent titles" in seen["user"] and "Marcus Aurelius' Listening Rule" in seen["user"]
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
    assert experiments.import_stats(rows) == (3, 4, 0, 1)  # 3 naše, 4 řádky, 0 bez varianty, 1 čerstvý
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
        {"youtube_id": "duqySkMGMos", "views": 135, "avg_pct": 63.47, "stayed_pct": 56.03,
         "title": "Why a 50-Person SpaceX Was Destined to Beat Giants #shorts"}]


def test_write_scripts_assigns_endings_and_filter_allows_short_loops(monkeypatch):
    from clipper import claude
    from clipper.config import ClientConfig, ExperimentsConfig, ExplainerConfig
    from clipper.explainer.scripts import Line, Script, ScriptPlan, filter_scripts, write_scripts
    from clipper.transcribe import Segment, Transcript

    seen = {}
    text = " ".join(f"w{i}" for i in range(50))  # 50 slov: smyčka projde, standardní short ne

    def fake_parse(system, user, model, **kw):
        seen["user"] = user
        return ScriptPlan(scripts=[Script(angle=f"a{i}", title="t", lines=[Line(text=text, broll=["y"])],
                                          description="d", hashtags=[], source_ts=0, score=80, hook_style="story")
                                   for i in range(4)])

    monkeypatch.setattr(claude, "parse", fake_parse)
    cfg = ClientConfig(name="x", explainer=ExplainerConfig(
        shorts_per_episode=2, experiments=ExperimentsConfig(ending=["cta", "loop"])))
    t = Transcript(words=[], segments=[Segment(text="hello", s=0, e=1)])
    out = write_scripts(t, cfg, "Ep", [])
    assert "Ending experiment" in seen["user"] and "SEAMLESS LOOP" in seen["user"]
    assert "Hook experiment" not in seen["user"]
    assert Counter(s.ending for s in out) == {"cta": 2, "loop": 2}
    assert all(s.hook_style == "" for s in out)  # háček se netestuje → prázdné, i kdyby ho Claude vyplnil
    kept = filter_scripts(out, t, cfg)
    assert [s.ending for s in kept] == ["loop", "loop"]


def test_ending_experiment_ranks_by_average_viewed(tmp_path):
    from clipper.db import Clip, ClipKind, ClipStatus, Post, PostStatus, Video, VideoStatus, session, utcnow
    (tmp_path / "config" / "clients").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "clients" / "ch.yaml").write_text(
        'mode: explainer\nexplainer: {experiments: {ending: [cta, loop]}}\n')
    old = utcnow() - timedelta(days=5)
    with session() as s:
        s.add(Video(id="v", client="ch", source="x", title="Zdroj", status=VideoStatus.DONE))
        for i, (ending, yt) in enumerate([("cta", "abcdefghij1"), ("loop", "abcdefghij2")], 1):
            s.add(Clip(id=i, video_id="v", idx=i, kind=ClipKind.SHORT, start=0, end=30, title=f"K{i}",
                       status=ClipStatus.PUBLISHED, payload_json=json.dumps({"exp": {"ending": ending}})))
            s.add(Post(clip_id=i, client="ch", scheduled_at=old, status=PostStatus.PUBLISHED,
                       response=json.dumps({"results": [{"platform": "youtube", "platform_post_id": yt}]})))
        s.commit()
    # cta: víc lidí zůstalo (stayed), loop: víc dokoukáno (avg) → vede loop
    experiments.import_stats(experiments.parse_export(CSV.encode(), "t.csv"))
    experiments.import_stats([{"youtube_id": "abcdefghij2", "views": 300, "stayed_pct": 48.0,
                               "avg_pct": 112.0}])
    [rep] = experiments.report()
    assert rep.metric == "avg_pct"
    assert [(r.variant, r.leader) for r in rep.rows] == [("cta", False), ("loop", True)]


def test_loop_short_renders_without_spoken_cta(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from clipper import notify, pipeline
    from clipper.config import ClientConfig, ExplainerConfig
    from clipper.db import Clip, ClipKind, ClipStatus, Video, session
    from clipper.explainer import produce as produce_mod

    calls = []

    def fake_produce(lines, broll, cfg, out, **kw):
        calls.append((lines, broll, kw))
        return SimpleNamespace(file=out, duration=25.0, credits=[], gameplay_credits=[], voice="v",
                               gameplay_segment=None, music=None, sfx=[], clean_frame=None)

    monkeypatch.setattr(produce_mod, "produce", fake_produce)
    monkeypatch.setattr(notify, "send", lambda *a, **k: None)
    cfg = ClientConfig(name="ch", mode="explainer", explainer=ExplainerConfig(cta="Follow us."))
    line = {"text": "Hook.", "broll": ["x"], "emphasis": [], "graphic": None}
    with session() as s:
        s.add(Video(id="v", client="ch", source="x", title="Ep"))
        for i, ending in enumerate(["cta", "loop"], 1):
            s.add(Clip(video_id="v", idx=i, kind=ClipKind.SHORT, start=0, end=0, title=f"K{i}",
                       status=ClipStatus.PLANNED, payload_json=json.dumps(
                           {"lines": [line], "description": "Desc.", "exp": {"ending": ending}})))
        s.commit()
        v = s.get(Video, "v")
    pipeline._step_explainer_render(v, cfg)
    (cta_lines, cta_broll, cta_kw), (loop_lines, loop_broll, loop_kw) = calls
    assert cta_lines == ["Hook.", "Follow us."] and len(cta_broll) == 2 and not cta_kw["loop"]
    assert loop_lines == ["Hook."] and len(loop_broll) == 1 and len(loop_kw["graphics"]) == 1 and loop_kw["loop"]
    with session() as s:
        descs = {c.idx: c.description for c in s.exec(pipeline.select(Clip))}
    assert "Follow us." not in descs[1] and descs[2].startswith("Desc.\n\nFollow us.")


def test_filter_rejects_scripts_over_word_limit():
    from clipper.config import ClientConfig
    from clipper.explainer.scripts import Line, Script, filter_scripts
    from clipper.transcribe import Segment, Transcript

    def script(n, ending=""):
        text = " ".join(f"w{i}" for i in range(n))
        return Script(angle="a", title=f"{n}{ending}", lines=[Line(text=text, broll=["y"])], description="d",
                      hashtags=[], source_ts=0, score=80, ending=ending)

    t = Transcript(words=[], segments=[Segment(text="hello", s=0, e=1)])
    kept = filter_scripts([script(130), script(150), script(80, "loop"), script(110, "loop")], t,
                          ClientConfig(name="x"))
    assert sorted(s.title for s in kept) == ["130", "80loop"]


def test_import_matches_truncated_response_and_title_and_counts_unassigned(tmp_path):
    from clipper.db import Clip, ClipKind, ClipStatus, Post, PostStatus, Video, VideoStatus, session, utcnow
    (tmp_path / "config" / "clients").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "clients" / "ch.yaml").write_text(
        'mode: explainer\nexplainer: {experiments: {hook: [question, story]}}\n')
    old = utcnow() - timedelta(days=5)
    full = json.dumps({"status": "completed", "results": [
        {"platform": "instagram", "success": True, "platform_post_id": "17890000000000000", "url": "x" * 300},
        {"platform": "youtube", "success": True, "platform_post_id": "abcdefghij1", "url": "y" * 5000}]})
    responses = [full[:4000],  # oříznutá odpověď = neplatný JSON, ID je ale v textu
                 json.dumps({"status": "completed", "results": []}),  # ID chybí → párovat podle názvu
                 json.dumps({"results": [{"platform": "youtube", "platform_post_id": "abcdefghij3"}]})]
    with session() as s:
        s.add(Video(id="v", client="ch", source="x", title="Zdroj", status=VideoStatus.DONE))
        for i, (resp, exp) in enumerate(zip(responses, [{"hook": "question"}, {"hook": "story"}, {}]), 1):
            s.add(Clip(id=i, video_id="v", idx=i, kind=ClipKind.SHORT, start=0, end=50, title=f"Title {i}",
                       status=ClipStatus.PUBLISHED, payload_json=json.dumps({"exp": exp})))
            s.add(Post(clip_id=i, client="ch", scheduled_at=old, status=PostStatus.PUBLISHED, response=resp))
        s.commit()
    rows = [{"youtube_id": "abcdefghij1", "views": 10, "avg_pct": 50.0, "stayed_pct": 60.0, "title": "x"},
            {"youtube_id": "abcdefghij2", "views": 20, "avg_pct": 50.0, "stayed_pct": 70.0,
             "title": "Title 2 #shorts"},
            {"youtube_id": "abcdefghij3", "views": 30, "avg_pct": 50.0, "stayed_pct": 80.0, "title": "Title 3"}]
    assert experiments.import_stats(rows) == (3, 3, 1, 0)  # třetí short je bez varianty
    [rep] = experiments.report()
    assert {r.variant: r.with_data for r in rep.rows} == {"question": 1, "story": 1}


def test_reject_cancels_scheduled_post_but_not_published(tmp_path, monkeypatch):
    from clipper import notify, pipeline
    from clipper.db import Clip, ClipKind, ClipStatus, Post, PostStatus, Video, session, utcnow
    (tmp_path / "config" / "clients").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "clients" / "ch.yaml").write_text("mode: explainer\n")
    monkeypatch.setattr(notify, "update_status", lambda *a, **k: None)
    with session() as s:
        s.add(Video(id="v", client="ch", source="x", title="Zdroj"))
        for i, (cs, ps) in enumerate([(ClipStatus.SCHEDULED, PostStatus.SCHEDULED),
                                      (ClipStatus.PUBLISHED, PostStatus.PUBLISHED)], 1):
            s.add(Clip(id=i, video_id="v", idx=i, kind=ClipKind.SHORT, start=0, end=30, title=f"K{i}", status=cs))
            s.add(Post(clip_id=i, client="ch", scheduled_at=utcnow(), status=ps))
        s.commit()
    assert pipeline.decide(1, False).status == ClipStatus.REJECTED
    assert pipeline.decide(2, False).status == ClipStatus.PUBLISHED  # vydané se nemění
    with session() as s:
        assert [p.clip_id for p in s.exec(pipeline.select(Post))] == [2]


def test_disabled_channel_publishes_nothing(tmp_path, monkeypatch):
    from clipper import pipeline
    from clipper.db import Clip, ClipKind, ClipStatus, Post, PostStatus, Video, session, utcnow
    from clipper.publish import upload_post
    (tmp_path / "config" / "clients").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "clients" / "off.yaml").write_text("mode: explainer\npublish: {enabled: false}\n")
    sent = []
    monkeypatch.setattr(upload_post, "upload", lambda *a, **k: sent.append(a) or {})
    with session() as s:
        s.add(Video(id="v", client="off", source="x", title="Zdroj"))
        s.add(Clip(id=1, video_id="v", idx=1, kind=ClipKind.SHORT, start=0, end=30, title="K",
                   status=ClipStatus.SCHEDULED, file_path="x.mp4"))
        s.add(Post(clip_id=1, client="off", scheduled_at=utcnow(), status=PostStatus.SCHEDULED))
        s.commit()
    assert pipeline.publish_due() == 0 and not sent
    with session() as s:
        assert s.get(Post, 1).status == PostStatus.SCHEDULED  # počká, nic se neztratí
