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
    assert d["categoryId"] == ["22"]
    assert d["containsSyntheticMedia"] == ["false"]  # neutrální AI vypravěč štítek nepotřebuje
    s = {}
    for k, v in build_fields(cfg, "T", "D", [], "rid", kind="short"):
        s.setdefault(k, []).append(v)
    assert s["is_aigc"] == ["true"] and s["is_ai_generated"] == ["true"]
    assert s["containsSyntheticMedia"] == ["false"]  # alias z Instagramu nesmí YouTube označit
    labeled = dict(build_fields(cfg.model_copy(update={"youtube_ai_label": True}), "T", "D", [], "rid", kind="short"))
    assert labeled["containsSyntheticMedia"] == "true"
    assert s["youtube_title"] == ["T #shorts"]
    c = dict(build_fields(cfg, "T", "D", [], "rid", kind="cut"))
    assert "is_aigc" not in c and c["containsSyntheticMedia"] == "false"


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


def _fake_gameplay(tmp_path, seconds=120):
    import subprocess
    d = tmp_path / "gameplay"
    d.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=s=64x64:r=10:d={seconds}",
                    "-c:v", "libx264", "-preset", "ultrafast", str(d / "g.mp4")], check=True)
    return d


def _fresh_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    import clipper.db as db
    from clipper.config import get_settings
    get_settings.cache_clear()
    db._engine = None


def test_gameplay_track_is_continuous_and_remembers_usage(tmp_path, monkeypatch):
    import random

    from clipper.explainer.broll import GameplayTrack
    _fresh_settings(tmp_path, monkeypatch)
    files = sorted(_fake_gameplay(tmp_path).glob("*.mp4"))
    t1 = GameplayTrack(files, need=30, rng=random.Random(1))
    a, b = t1.take(4.0), t1.take(3.5)
    assert b.offset == a.offset + 4.0 and not a.loop  # navazuje, žádný skok
    # Další videa dostanou jiné, nepřekrývající se úseky
    starts = [t1.cursor - 7.5] + [GameplayTrack(files, need=30, rng=random.Random(s)).cursor for s in (2, 3)]
    for i, x in enumerate(starts):
        for y in starts[i + 1:]:
            assert abs(x - y) >= 30, starts


def test_gameplay_mode_uses_one_continuous_shot(tmp_path, monkeypatch):
    from clipper.explainer.broll import BrollPicker
    _fresh_settings(tmp_path, monkeypatch)
    gp = _fake_gameplay(tmp_path)
    picker = BrollPicker(ExplainerConfig(background="mix", gameplay_ratio=1.0, gameplay_dir=gp), "portrait",
                         total=20)
    shots = _plan_shots(picker, [["a"], ["b"], ["c"]], [(0, 5), (5, 9), (9, 20)])
    offs = [(s.offset, e - st) for s, st, e in shots]
    assert all(abs(o2 - (o1 + d1)) < 1e-6 for (o1, d1), (o2, _) in zip(offs, offs[1:]))  # mix navazuje


def test_pixabay_stock_prefers_matching_orientation(tmp_path, monkeypatch):
    import httpx

    from clipper.explainer import broll
    _fresh_settings(tmp_path, monkeypatch)
    monkeypatch.setenv("PIXABAY_API_KEY", "k")
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    from clipper.config import get_settings
    get_settings.cache_clear()

    def vids(w, h):
        return {"large": {"url": "", "width": 0, "height": 0},
                "medium": {"url": f"https://cdn/{w}x{h}.mp4", "width": w, "height": h}}
    payload = {"hits": [
        {"id": 1, "duration": 20, "user": "Wide", "videos": vids(1920, 1080)},
        {"id": 2, "duration": 20, "user": "Tall", "videos": vids(1080, 1920)},
    ]}
    monkeypatch.setattr(broll.httpx, "get", lambda *a, **k: httpx.Response(
        200, json=payload, request=httpx.Request("GET", "https://pixabay.com/api/videos/")))
    picker = broll.BrollPicker(ExplainerConfig(background="pexels", gameplay_dir=tmp_path / "none"), "portrait")
    (picker.cache / "pixabay_2_1080.mp4").write_bytes(b"x")  # už stažené → bez sítě
    shot = picker.shot(["ocean waves"], 4.0)
    assert shot.path.name == "pixabay_2_1080.mp4"
    assert picker.credits == ["Tall (Pixabay)"]
    get_settings.cache_clear()


def _pixabay_mock(monkeypatch, hits):
    import httpx

    from clipper.explainer import broll
    monkeypatch.setenv("PIXABAY_API_KEY", "k")
    from clipper.config import get_settings
    get_settings.cache_clear()
    payload = {"hits": [{"id": i, "duration": 20, "user": f"U{i}",
                         "videos": {"medium": {"url": f"https://cdn/{i}.mp4", "width": 1080, "height": 1920}}}
                        for i in hits]}
    monkeypatch.setattr(broll.httpx, "get", lambda *a, **k: httpx.Response(
        200, json=payload, request=httpx.Request("GET", "https://pixabay.com/api/videos/")))
    return broll


def test_stock_memory_avoids_reuse_across_videos(tmp_path, monkeypatch):
    broll = _pixabay_mock(monkeypatch, [1, 2])
    cfg = ExplainerConfig(background="stock", gameplay_dir=tmp_path / "none")
    first = broll.BrollPicker(cfg, "portrait", seed=0)
    for i in (1, 2):
        (first.cache / f"pixabay_{i}_1080.mp4").write_bytes(b"x")
    a = first.shot(["kw"], 4.0).path.name
    # nové video (nová instance → paměť z DB): stejný záběr nedostane, dokud je jiný k dispozici
    for seed in range(5):
        b = broll.BrollPicker(cfg, "portrait", seed=seed).shot(["kw"], 4.0).path.name
        assert b != a
        a = b  # i tenhle je teď „nedávno použitý“ → další video vezme ten druhý


def test_mix_reserves_only_used_gameplay_and_rerender_reuses_segment(tmp_path, monkeypatch):
    import json

    from clipper.db import kv_get
    from clipper.explainer.broll import BrollPicker
    gp = _fake_gameplay(tmp_path)
    _pixabay_mock(monkeypatch, list(range(1, 21)))
    cfg = ExplainerConfig(background="mix", gameplay_ratio=0.5, gameplay_dir=gp)
    picker = BrollPicker(cfg, "portrait", seed=3, total=40)
    for i in range(1, 21):
        (picker.cache / f"pixabay_{i}_1080.mp4").write_bytes(b"x")
    shots = _plan_shots(picker, [["a"]] * 8, [(i * 5.0, i * 5.0 + 5) for i in range(8)])
    used_gp = sum(e - s for sh, s, e in shots if sh.path and sh.path.parent == gp)
    mem = json.loads(kv_get("gameplay_used:g.mp4"))
    assert 0 < used_gp < 40  # část záběrů je stock
    assert len(mem) == 1 and abs((mem[0][1] - mem[0][0]) - used_gp) < 0.05  # rezervace = skutečná spotřeba
    # přerenderování s uloženým úsekem: stejné místo a žádná nová rezervace
    seg = picker.gameplay_segment
    again = BrollPicker(cfg, "portrait", seed=3, total=40, gameplay_hint=seg)
    shots2 = _plan_shots(again, [["a"]] * 8, [(i * 5.0, i * 5.0 + 5) for i in range(8)])
    first_gp = next(sh for sh, _, _ in shots2 if sh.path and sh.path.parent == gp)
    assert abs(first_gp.offset - seg["start"]) < 1e-6
    assert len(json.loads(kv_get("gameplay_used:g.mp4"))) == 1


def test_cleanup_removes_only_stale_files(tmp_path):
    import os
    import time

    from clipper.cleanup import cleanup
    from clipper.config import get_settings
    broll_dir = get_settings().data_dir / "broll"
    (broll_dir / "search").mkdir(parents=True)
    old, fresh = broll_dir / "old.mp4", broll_dir / "fresh.mp4"
    stale_search = broll_dir / "search" / "q.json"
    for f in (old, fresh, stale_search):
        f.write_bytes(b"x" * 10)
    past = time.time() - 40 * 86400
    os.utime(old, (past, past))
    os.utime(stale_search, (past, past))
    assert cleanup(dry_run=True)["files"] == 2 and old.exists()
    cleanup()
    assert not old.exists() and not stale_search.exists() and fresh.exists()


def test_music_gain_equalizes_quiet_and_loud_tracks(tmp_path):
    import subprocess

    from clipper.explainer.compose import loudness, music_gain_db

    def tone(name, vol):
        p = tmp_path / name
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:d=6", "-af",
                        f"volume={vol}dB", str(p)], check=True)
        return p

    voice, quiet, loud = tone("voice.wav", -10), tone("quiet.wav", -30), tone("loud.wav", -5)
    for track in (quiet, loud):
        gain = music_gain_db(track, voice, gap_db=18)
        assert abs((loudness(track) + gain) - (loudness(voice) - 18)) < 0.5  # vždy 18 dB pod hlasem
    assert any(k.startswith("loud.wav|") for k in __import__("json").loads(
        (tmp_path / "data" / "music_loudness.json").read_text()))  # cache (cwd = tmp_path)


def test_remix_audio_command_keeps_video_and_uses_stored_music(tmp_path):
    import subprocess

    from typer.testing import CliRunner

    from clipper.cli import app
    from clipper.db import Clip, ClipKind, ClipStatus, Video, VideoStatus, session
    from clipper.download import probe

    (tmp_path / "config" / "clients").mkdir(parents=True)
    (tmp_path / "config" / "clients" / "ch.yaml").write_text("mode: explainer\nexplainer: {music_dir: nic}\n")
    d = tmp_path / "data" / "videos" / "v" / "shorts"
    d.mkdir(parents=True)
    run = lambda *a: subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)  # noqa: E731
    video, voice, music = d / "short_1.mp4", d / "short_1.voice.mp3", tmp_path / "track.mp3"
    run("-f", "lavfi", "-i", "testsrc=s=90x160:r=10:d=3", "-f", "lavfi", "-i", "sine=d=3",
        "-c:v", "libx264", "-preset", "ultrafast", "-shortest", str(video))
    run("-f", "lavfi", "-i", "sine=f=300:d=3", str(voice))
    run("-f", "lavfi", "-i", "sine=f=600:d=1", str(music))
    with session() as s:
        s.add(Video(id="v", client="ch", source="x", status=VideoStatus.DONE))
        s.add(Clip(id=1, video_id="v", idx=1, kind=ClipKind.SHORT, start=0, end=3, file_path=str(video),
                   status=ClipStatus.AWAITING_APPROVAL, payload_json=f'{{"music": "{music}"}}'))
        s.commit()
    before = video.read_bytes()
    res = CliRunner().invoke(app, ["remix-audio"])
    assert res.exit_code == 0, res.output
    assert "Přemícháno 1 z 1" in res.output
    assert video.read_bytes() != before and abs(probe(video)["duration"] - 3) < 0.2


def test_keywords_colored_and_active_word_pops():
    from clipper.config import SubtitleStyle
    from clipper.explainer.produce import keyword_tokens
    from clipper.subtitles import build_ass, title_event
    from clipper.transcribe import Word

    kw = keyword_tokens(["It made $20 billion.", "The founder said no."], [[], ["founder", "the"]])
    assert kw == {"20", "founder"}  # čísla automaticky, výplňová slova pryč
    ws = [Word(w=w, s=i * 0.3, e=i * 0.3 + 0.25) for i, w in enumerate("It made $20 billion".split())]
    ass = build_ass(ws, 0, 2, SubtitleStyle(uppercase=True), keywords=kw)
    events = [ln for ln in ass.splitlines() if ln.startswith("Dialogue: 0")]
    hl = "\\c&H0000D4FF"
    with20 = [e for e in events if "$20" in e]
    assert len(with20) == 3 and all(f"{{{hl}" in e.split("$20")[0][-40:] for e in with20)  # barva pořád
    assert "\\fscx104" not in "".join(events) and "\\fscx112" not in "".join(events)  # řádek neposkakuje
    assert "\\fscx96\\fscy96\\t(0,90,\\fscx100\\fscy100)" in events[0]  # jen naskočí a zůstane
    assert events[0].split("}", 1)[1].startswith("IT")  # vyslovené slovo plné
    assert "\\1a&H80&" in events[0].split("MADE")[0] + "MADE"  # „MADE“ ještě nezaznělo → průhledné
    assert "\\1a" not in events[2]  # u posledního slova je už všechno plné
    assert hl not in events[0].split("MADE")[0]  # obyčejné slovo barvu nedostane
    title = title_event("Hello world", 0, 2, SubtitleStyle(title_box=True))
    assert ",Title," in title and "Style: Title" in ass


def test_plan_sfx_cuts_pops_and_spacing(tmp_path):
    from clipper.config import ExplainerConfig
    from clipper.explainer.broll import Shot
    from clipper.explainer.produce import _cut_times, plan_sfx
    from clipper.transcribe import Word

    for kind in ("whoosh", "pop", "hit"):
        (tmp_path / kind).mkdir()
        (tmp_path / kind / f"{kind}.wav").write_bytes(b"x")
    from pathlib import Path
    g, s1, s2 = Path("g.mp4"), Path("a.mp4"), Path("b.mp4")
    shots = [(Shot(s1, 0, 4, credit="x"), 0, 4), (Shot(s2, 0, 1, credit="x"), 4, 5),
             (Shot(g, 10, 3), 5, 8), (Shot(g, 13, 3), 8, 11), (Shot(s1, 0, 3, credit="x"), 11, 14)]
    assert _cut_times(shots) == [4, 5, 11]  # navazující gameplay (8 s) není střih
    words = [Word(w="profit", s=2.0, e=2.3), Word(w="94%", s=9.0, e=9.3), Word(w="94", s=9.5, e=9.8)]
    ev = plan_sfx(ExplainerConfig(sfx_dir=tmp_path), shots, words, {"94"}, 0, title=True)
    kinds = [(round(t, 2), p.parent.name) for t, p in ev]
    assert kinds == [(0.0, "hit"), (3.85, "whoosh"), (9.0, "pop"), (10.85, "whoosh")]  # 5 s < 2 s od 4 s
    assert plan_sfx(ExplainerConfig(sfx_dir=tmp_path / "nic"), shots, words, {"94"}, 0, True) == []


def test_compose_with_motion_grade_progress_and_sfx(tmp_path):
    import subprocess

    from clipper.config import SubtitleStyle
    from clipper.download import probe
    from clipper.explainer.broll import Shot
    from clipper.explainer.compose import compose
    from clipper.subtitles import write_ass
    from clipper.transcribe import Word

    run = lambda *a: subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)  # noqa: E731
    clip, voice, fx = tmp_path / "s.mp4", tmp_path / "v.wav", tmp_path / "fx.wav"
    run("-f", "lavfi", "-i", "testsrc=s=320x240:r=30:d=3", "-c:v", "libx264", "-preset", "ultrafast", str(clip))
    run("-f", "lavfi", "-i", "sine=f=300:d=2", str(voice))
    run("-f", "lavfi", "-i", "sine=f=900:d=0.2", str(fx))
    ass = write_ass(tmp_path / "s.ass", [Word(w="ahoj", s=0.1, e=0.8)], 0, 2, SubtitleStyle(), width=180,
                    height=320, keywords={"ahoj"})
    out = compose([(Shot(clip, 0, 1, credit="x"), 0, 1), (Shot(clip, 1, 1, credit="x"), 1, 2)], voice, ass,
                  tmp_path / "out.mp4", 180, 320, None, 18, motion=True, grade="warm", progress_color="#FFD400",
                  sfx=[(0.0, fx), (1.0, fx)])
    assert abs(probe(out)["duration"] - 2) < 0.2


def test_graphics_validation_compact_and_render(tmp_path):
    from clipper.config import ClientConfig, ExplainerConfig, ThumbnailConfig
    from clipper.explainer.graphics import compact, render, valid
    from clipper.explainer.scripts import Graphic

    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    cfg = ClientConfig(name="x", explainer=ExplainerConfig(thumbnail=ThumbnailConfig(
        font=root / "assets/brand/fonts/Montserrat.ttf", logo=None)))
    cmp = Graphic(kind="compare", prefix="$", items=[{"label": "A", "value": 383_285_000_000},
                                                     {"label": "B", "value": 2e11}])
    assert compact(cmp) == ([383.285, 200.0], "B", 1)
    assert not valid(Graphic(kind="compare", items=[{"label": "A", "value": 1}]))  # chybí druhá hodnota
    assert not valid(Graphic(kind="timeline", items=[{"label": "A", "value": 3}, {"label": "B", "value": 9}]))
    pattern = render(cfg, cmp, 360, 640, "#FFD400", tmp_path / "g")
    frames = sorted(pattern.parent.glob("f_*.png"))
    assert len(frames) == 30
    from PIL import Image
    last = Image.open(frames[-1])
    assert last.mode == "RGBA" and last.getpixel((5, 5))[3] > 100  # ztmavené pozadí


def test_compose_overlays_infographic(tmp_path):
    import subprocess

    from PIL import Image

    from clipper.config import SubtitleStyle
    from clipper.download import probe
    from clipper.explainer.broll import Shot
    from clipper.explainer.compose import compose
    from clipper.subtitles import write_ass

    run = lambda *a: subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)  # noqa: E731
    clip, voice = tmp_path / "s.mp4", tmp_path / "v.wav"
    run("-f", "lavfi", "-i", "color=c=black:s=180x320:r=30:d=3", "-c:v", "libx264", "-preset", "ultrafast", str(clip))
    run("-f", "lavfi", "-i", "sine=f=300:d=3", str(voice))
    g = tmp_path / "g"
    g.mkdir()
    for n in range(5):
        Image.new("RGBA", (180, 320), (255, 0, 0, 255)).save(g / f"f_{n:03d}.png")
    ass = write_ass(tmp_path / "s.ass", [], 0, 3, SubtitleStyle(), width=180, height=320)
    out = compose([(Shot(clip, 0, 3), 0, 3)], voice, ass, tmp_path / "o.mp4", 180, 320, None, 18,
                  overlays=[(g / "f_%03d.png", 1.0, 2.0)])
    assert abs(probe(out)["duration"] - 3) < 0.2

    def red(t):  # průměrná červená ve snímku v čase t
        f = tmp_path / f"t{t}.png"
        run("-ss", str(t), "-i", str(out), "-frames:v", "1", str(f))
        return Image.open(f).convert("RGB").resize((1, 1)).getpixel((0, 0))[0]
    assert red(0.5) < 40 and red(1.5) > 200 and red(2.6) < 40  # grafika jen ve svém okně


def test_stock_mode_never_falls_back_to_gameplay(tmp_path, monkeypatch):
    from clipper.explainer.broll import BrollPicker
    gp = _fake_gameplay(tmp_path, seconds=5)
    _pixabay_mock(monkeypatch, [1])
    picker = BrollPicker(ExplainerConfig(background="stock", gameplay_dir=gp), "portrait")
    (picker.cache / "pixabay_1_1080.mp4").write_bytes(b"x")
    # jediný kandidát vyřazený kontrolou záběrů → dřív gameplay, teď ten stock záběr
    shot = picker.shot(["kw"], 4.0, avoid={"pixabay_1_1080"})
    assert not shot.pending and shot.path and shot.path.parent != gp


def test_longform_can_use_its_own_voice(tmp_path, monkeypatch):
    import pytest

    from clipper.config import ClientConfig
    from clipper.explainer import produce as produce_mod

    seen = []

    class Stop(Exception):
        pass

    def fake_synthesize(text, provider, voice, instructions, out):
        seen.append((provider, voice))
        raise Stop

    monkeypatch.setattr(produce_mod, "synthesize", fake_synthesize)
    cfg = ClientConfig(name="x", explainer=ExplainerConfig(
        tts_provider="elevenlabs", voices=["EL1"], longform_tts_provider="openai", longform_voices=["verse"]))
    for landscape in (False, True):
        with pytest.raises(Stop):
            produce_mod.produce(["Hi."], [["a"]], cfg, tmp_path / "o.mp4", landscape=landscape)
    assert seen == [("elevenlabs", "EL1"), ("openai", "verse")]


def test_verified_shots_go_to_their_own_sentence(tmp_path, monkeypatch):
    """Dřív vnitřní smyčka přepsala index věty: schválené záběry 1. věty dostával 1. záběr každé věty."""
    from clipper.explainer.broll import BrollPicker, Stock
    _fresh_settings(tmp_path, monkeypatch)
    _pixabay_mock(monkeypatch, list(range(1, 13)))
    picker = BrollPicker(ExplainerConfig(background="stock", gameplay_dir=tmp_path / "none"), "portrait")
    for i in range(1, 13):
        (picker.cache / f"pixabay_{i}_1080.mp4").write_bytes(b"x")
    hook = Stock("pixabay_1_1080", 20, 1080, 1920, "u", "U1", "Pixabay")
    other = Stock("pixabay_10_1080", 20, 1080, 1920, "u", "U10", "Pixabay")  # až 10. ve výsledcích
    # 2 věty; druhá je dlouhá (3 záběry). Kontrola: věta 0 → hook, věta 1 → other
    shots = _plan_shots(picker, [["a"], ["b"]], [(0, 4), (4, 17)], prefer={0: [hook], 1: [other]},
                        avoid={0: set(), 1: {"pixabay_1_1080"}})
    names = [sh.path.name for sh, _, _ in shots]
    assert names[0] == "pixabay_1_1080.mp4"
    assert names[1] == "pixabay_10_1080.mp4"  # první záběr 2. věty = její schválený, ne ten z 1. věty
    assert "pixabay_1_1080.mp4" not in names[1:]
