from datetime import UTC, datetime

from clipper.config import PublishConfig, SubtitleStyle
from clipper.publish.schedule import next_slots
from clipper.publish.upload_post import build_fields
from clipper.reframe import Layout
from clipper.select.heatmap import find_peaks, window
from clipper.select.snap import overlap, snap
from clipper.subtitles import build_ass, group_lines
from clipper.transcribe import Word


def words_from(text: str, start: float = 0.0, step: float = 0.4) -> list[Word]:
    out, t = [], start
    for w in text.split():
        out.append(Word(w=w, s=round(t, 2), e=round(t + step - 0.05, 2)))
        t += step
    return out


def test_find_peaks_respects_gap_and_intro():
    hm = [{"start_time": i * 5, "end_time": i * 5 + 5, "value": v}
          for i, v in enumerate([1.0, 0.2, 0.9, 0.85, 0.1, 0.3, 0.7] + [0.1] * 30)]
    peaks = find_peaks(hm, n=3, min_gap=20)
    times = [p for p, _ in peaks]
    assert 2.5 not in times  # intro ignorováno
    assert all(abs(a - b) >= 20 for i, a in enumerate(times) for b in times[i + 1:])
    assert peaks[0][1] == 0.9


def test_find_peaks_empty():
    assert find_peaks(None) == [] and find_peaks([]) == []


def test_window_clamped():
    assert window(10, 100) == (0.0, 55.0)
    assert window(90, 100) == (75.0, 100)


def test_snap_to_sentence_boundaries():
    text = ("Úvod něco. " * 10 + "Tohle je silný hook věty. " + "Další obsah pokračuje dál. " * 20).strip()
    ws = words_from(text)
    hook_idx = next(i for i, w in enumerate(ws) if w.w == "Tohle")
    s, e = snap(ws, ws[hook_idx].s + 1.0, ws[hook_idx].s + 31.0, 25, 60)
    assert abs(s - (ws[hook_idx].s - 0.15)) < 0.2 or s >= ws[hook_idx - 1].e
    end_word = min(ws, key=lambda w: abs(w.e - e))
    assert end_word.w.endswith(".")
    assert 25 <= e - s <= 60.5


def test_snap_enforces_max():
    ws = words_from("slovo " * 400)
    s, e = snap(ws, 10, 200, 25, 60)
    assert e - s <= 60.5


def test_overlap():
    assert overlap((0, 10), (5, 15)) == 0.5
    assert overlap((0, 10), (20, 30)) == 0


def test_group_lines_breaks_on_punct():
    lines = group_lines(words_from("Ahoj, jak se máš dnes večer"), max_words=3, max_chars=20)
    assert [w.w for w in lines[0]] == ["Ahoj,"]
    assert all(len(line) <= 3 for line in lines)


def test_build_ass_relative_times_and_highlight():
    ws = words_from("první druhé třetí čtvrté", start=100.0)
    ass = build_ass(ws, 100.0, 102.0, SubtitleStyle(uppercase=True))
    assert "PlayResX: 1080" in ass
    assert "Dialogue: 0,0:00:00.00" in ass
    assert "PRVNÍ" in ass and "\\c&H0000D4FF" in ass


def test_crop_expr():
    lay = Layout("crop", 1920, 1080, 606, [(0.0, 100), (3.5, 400), (7.0, 700)])
    assert lay.crop_x_expr() == "if(lt(t,3.50),100,if(lt(t,7.00),400,700))"
    assert Layout("crop", 1920, 1080, 606, [(0.0, 50)]).crop_x_expr() == "50"


def test_next_slots_respects_limits():
    cfg = PublishConfig(timezone="Europe/Prague", slots=["10:00", "18:00"], max_per_day=1)
    now = datetime(2026, 11, 3, 6, 0)  # 07:00 Praha
    slots = next_slots(cfg, [], 3, now_utc=now)
    assert slots == [datetime(2026, 11, 3, 9, 0, tzinfo=UTC), datetime(2026, 11, 4, 9, 0, tzinfo=UTC),
                     datetime(2026, 11, 5, 9, 0, tzinfo=UTC)]
    slots2 = next_slots(cfg, [slots[0]], 1, now_utc=now)
    assert slots2 == [datetime(2026, 11, 4, 9, 0, tzinfo=UTC)]


def test_upload_fields():
    cfg = PublishConfig(profile="acme", platforms=["youtube", "tiktok"])
    f = build_fields(cfg, "Titulek", "Popis", ["#a", "b"], "rid")
    d = {}
    for k, v in f:
        d.setdefault(k, []).append(v)
    assert d["platform[]"] == ["youtube", "tiktok"]
    assert d["youtube_title"] == ["Titulek #shorts"]
    assert d["tiktok_title"] == ["Titulek #a #b"]
    assert d["tags[]"] == ["a", "b"]
    assert "instagram_title" not in d


def _events(ass: str):
    import re

    def t(x):
        h, m, s = x.split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    return sorted((t(a), t(b)) for a, b in re.findall(r"Dialogue: 0,([^,]+),([^,]+),", ass))


def test_subtitles_never_overlap_with_unordered_whisper_times():
    # Groq občas vrátí začátek slova dřív, než začalo předchozí ("a" 3.85 po "dolarů" 3.87)
    ws = [Word(w="zaplatil", s=3.0, e=3.5), Word(w="bys", s=3.5, e=3.7), Word(w="dolarů", s=3.87, e=4.3),
          Word(w="a", s=3.85, e=5.5), Word(w="zase", s=5.5, e=5.7), Word(w="tě", s=5.6, e=5.8),
          Word(w="vygeneruje", s=5.55, e=6.4)]
    ev = _events(build_ass(ws, 0.0, 7.0, SubtitleStyle(max_words=2)))
    assert ev and all(b[0] >= a[1] - 1e-9 for a, b in zip(ev, ev[1:]))


def test_subtitle_lines_fit_screen_width():
    import re

    from clipper.subtitles import SIDE_MARGIN, W, line_width
    style = SubtitleStyle(uppercase=True)
    ws = words_from("Já teď jsem třeba to nakrmil. Dal jsem tomu všechny naše bordové prezentace "
                    "za poslední dva roky a nejneuvěřitelnějšími výsledky")
    ass = build_ass(ws, 0.0, 30.0, style)
    for text in re.findall(r"Dialogue: 0,[^,]+,[^,]+,Default,,0,0,0,,(.*)", ass):
        plain = re.sub(r"\{[^}]*\}", "", text)
        scale = re.search(r"\\pos\(\d+,\d+\)\\fscx(\d+)", text)
        k = int(scale.group(1)) / 100 if scale else 1.0
        assert line_width(plain.split(), style) * k <= W - 2 * SIDE_MARGIN + 2, plain


def test_telegram_errors_never_contain_token(monkeypatch, caplog):
    import httpx

    from clipper import notify
    from clipper.config import get_settings
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:SECRET-TOKEN")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    get_settings.cache_clear()
    monkeypatch.setattr(notify.httpx, "post", lambda url, **k: httpx.Response(
        413, json={"description": "Request Entity Too Large"}, request=httpx.Request("POST", url)))
    notify.send("ahoj")
    try:
        notify._call("sendVideo", data={})
    except notify.TelegramError as e:
        assert "SECRET" not in str(e) and "413" in str(e)
    assert "SECRET" not in caplog.text


def test_upload_post_multipart_encodes_repeated_fields(tmp_path):
    import httpx

    from clipper.publish.upload_post import build_fields, form_data
    cfg = PublishConfig(profile="default", platforms=["youtube", "tiktok"])
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fake")
    with video.open("rb") as f:
        req = httpx.Request("POST", "https://api.upload-post.com/api/upload",
                            data=form_data(build_fields(cfg, "T", "D", ["#a", "#b"], "rid", kind="short")),
                            files={"video": ("v.mp4", f, "video/mp4")})
        body = req.read()
    assert body.count(b'name="platform[]"') == 2 and body.count(b'name="tags[]"') == 2
    assert b'name="user"\r\n\r\ndefault' in body and b"fake" in body


def test_telegram_button_approves_clip_and_updates_message(tmp_path, monkeypatch):
    import httpx

    from clipper import notify, pipeline
    from clipper.config import get_settings
    from clipper.db import Clip, ClipKind, ClipStatus, Video, VideoStatus, session
    (tmp_path / "config" / "clients").mkdir(parents=True)
    (tmp_path / "config" / "clients" / "ch.yaml").write_text("mode: explainer\napproval: telegram\n")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:T")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    get_settings.cache_clear()
    with session() as s:
        s.add(Video(id="v1", client="ch", source="x", status=VideoStatus.DONE))
        s.add(Clip(id=5, video_id="v1", idx=1, kind=ClipKind.SHORT, start=0, end=50,
                   status=ClipStatus.AWAITING_APPROVAL))
        s.commit()
    updates = {"ok": True, "result": [{"update_id": 9, "callback_query": {
        "id": "cb", "data": "approve:5",
        "message": {"message_id": 77, "chat": {"id": 42}, "caption": "ch #5 Titulek"}}}]}
    sent = []
    monkeypatch.setattr(notify.httpx, "get", lambda url, **k: httpx.Response(
        200, json=updates, request=httpx.Request("GET", url)))

    def fake_post(url, data=None, **k):
        sent.append((url.rsplit("/", 1)[-1], data))
        return httpx.Response(200, json={"ok": True, "result": {}}, request=httpx.Request("POST", url))
    monkeypatch.setattr(notify.httpx, "post", fake_post)

    pipeline.handle_telegram_decisions()

    with session() as s:
        c = s.get(Clip, 5)
        assert c.status == ClipStatus.APPROVED and c.payload["tg"]["message_id"] == 77
    edit = next(d for m, d in sent if m == "editMessageCaption")
    assert edit["message_id"] == 77 and "✅ Schváleno" in edit["caption"] and "ch #5 Titulek" in edit["caption"]
    assert edit["reply_markup"] == '{"inline_keyboard":[]}'  # tlačítka zmizí
