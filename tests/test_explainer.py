import sqlite3

from clipper.config import ClientConfig, ExplainerConfig, PublishConfig
from clipper.explainer.broll import BrollPicker
from clipper.explainer.produce import _plan_shots
from clipper.explainer.scripts import Line, Script, filter_scripts, longest_copied_run
from clipper.explainer.timing import align_lines
from clipper.explainer.tts import _chunks
from clipper.publish.upload_post import build_fields
from clipper.transcribe import Segment, Transcript, Word


def words_from(text, start=0.0, step=0.35):
    out, t = [], start
    for w in text.split():
        out.append(Word(w=w, s=round(t, 2), e=round(t + step - 0.05, 2)))
        t += step
    return out


def test_align_lines_contiguous_and_ordered():
    lines = ["Amazon almost died in 2001.", "Then one memo changed everything.", "Here is what it said."]
    heard = words_from("amazon almost died in two thousand one then one memo changed everything here is what it said")
    times = align_lines(lines, heard, total=heard[-1].e + 0.2)
    assert times[0][0] == 0.0
    assert all(a[1] == b[0] for a, b in zip(times, times[1:]))
    assert times[1][0] == heard[7].s  # "then"
    assert times[2][0] == heard[12].s  # "here"


def test_align_lines_interpolates_missing():
    lines = ["First sentence here.", "Zzzz qqqq.", "Final words now."]
    heard = words_from("first sentence here something else final words now")
    times = align_lines(lines, heard, total=4.0)
    assert times[0][1] < times[1][1] < times[2][1] == 4.0


def test_longest_copied_run():
    src = "the quick brown fox jumps over the lazy dog every single morning"
    assert longest_copied_run("a quick brown fox jumps over the lazy cat", src) == 7
    assert longest_copied_run("totally different words here", src) == 0


def _script(score, text, title="t"):
    return Script(angle="a", title=title, lines=[Line(text=s, broll=["x"]) for s in text.split(". ")],
                  description="d", hashtags=["#a"], source_ts=1, score=score)


def test_filter_scripts_drops_copied_and_weak():
    copied = " ".join(f"word{i}" for i in range(80))
    t = Transcript(words=words_from(copied), segments=[Segment(text=copied, s=0, e=1)])
    cfg = ClientConfig(name="x", explainer=ExplainerConfig(min_score=50, shorts_per_episode=5))
    original = " ".join(f"fresh{i}" for i in range(90))
    out = filter_scripts([_script(90, copied, "copy"), _script(40, original, "weak"),
                          _script(80, original, "good")], t, cfg)
    assert [s.title for s in out] == ["good"]


def test_tts_chunks_respect_limit():
    text = ("This is a sentence. " * 400).strip()
    parts = _chunks(text)
    assert len(parts) > 1 and all(len(p) <= 3500 for p in parts)
    assert " ".join(parts) == text


def test_plan_shots_splits_long_lines(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from clipper.config import get_settings
    get_settings.cache_clear()
    picker = BrollPicker(ExplainerConfig(gameplay_dir=tmp_path / "none"), "portrait")
    shots = _plan_shots(picker, [["a", "b"], ["c"]], [(0.0, 9.0), (9.0, 11.0)])
    assert len(shots) == 3  # 9 s → 2 záběry, 2 s → 1 záběr
    assert shots[0][1] == 0.0 and shots[-1][2] == 11.0
    assert all(s.path is None for s, _, _ in shots)  # bez Pexels i gameplaye → barevné pozadí
    get_settings.cache_clear()


def test_upload_fields_longform_and_ai_flags():
    cfg = PublishConfig(profile="me", platforms=["youtube", "tiktok", "instagram"])
    d = {}
    for k, v in build_fields(cfg, "Big Title", "Desc", ["#x"], "rid", kind="longform"):
        d.setdefault(k, []).append(v)
    assert d["platform[]"] == ["youtube"] and d["youtube_title"] == ["Big Title"]
    s = {}
    for k, v in build_fields(cfg, "T", "D", [], "rid", kind="short"):
        s.setdefault(k, []).append(v)
    assert s["is_aigc"] == ["true"] and s["is_ai_generated"] == ["true"]
    assert s["youtube_title"] == ["T #shorts"]
    c = dict(build_fields(cfg, "T", "D", [], "rid", kind="cut"))
    assert "is_aigc" not in c


def test_db_migration_adds_columns(tmp_path, monkeypatch):
    db = tmp_path / "clipper.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE clip (id INTEGER PRIMARY KEY, video_id VARCHAR, idx INTEGER)")
    con.commit()
    con.close()
    from sqlalchemy import create_engine

    from clipper.db import _migrate
    _migrate(create_engine(f"sqlite:///{db}"))
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(clip)")}
    assert {"kind", "payload_json"} <= cols
