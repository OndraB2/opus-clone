"""Orchestrace: stavový automat videa a klipů, plánování a publikace.

Každý krok je idempotentní (mezivýsledky se cachují v data/videos/<id>/), takže po pádu
se pokračuje tam, kde se skončilo. Chybující video se opakuje s backoffem, max. MAX_ATTEMPTS×.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import timedelta
from pathlib import Path

from clipper import costs, notify
from clipper.config import ClientConfig, get_client, load_clients
from clipper.db import (Clip, ClipKind, ClipStatus, Post, PostStatus, Video, VideoStatus, kv_get, kv_set,
                        select, session, utcnow)
from clipper.download import extract_audio, fetch_info, fetch_section, is_local, probe, video_dir
from clipper.experiments import rotation
from clipper.ingest import books, folder, youtube_rss
from clipper.publish import upload_post
from clipper.publish.schedule import next_slots
from clipper.render import render_clip
from clipper.select import select_clips
from clipper.transcribe import Transcript, transcribe

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3


# ---------------------------------------------------------------- ingest

def poll_sources() -> int:
    """Průběžně: nová videa z YouTube kanálů a složek klientů."""
    new = 0
    for cfg in load_clients().values():
        new += youtube_rss.poll(cfg) + folder.poll(cfg)
    return new


def poll_books() -> int:
    """V pevný čas: další části knih do fronty (v rámci denního limitu)."""
    if budget_paused():
        return 0
    return sum(books.poll(cfg) for cfg in load_clients().values())


def discover_sources() -> int:
    """Automatické hledání epizod v žebříčcích podcastů (kanály s sources.discover.enabled)."""
    from clipper.ingest.discover import discover

    if budget_paused():
        return 0
    added = 0
    for cfg in load_clients().values():
        if not cfg.sources.discover.enabled:
            continue
        if cfg.mode != "explainer":
            log.warning("%s: discover funguje jen v mode: explainer (podcasty jsou jen audio)", cfg.name)
            continue
        try:
            added += len(discover(cfg))
        except Exception as e:  # noqa: BLE001
            log.exception("Objevování %s selhalo", cfg.name)
            notify.send(f"⚠️ {cfg.name}: hledání epizod selhalo: {e}"[:600])
    return added


# ---------------------------------------------------------------- video → klipy

def _save(obj) -> None:
    with session() as s:
        s.add(obj)
        s.commit()


def _step_transcribe(v: Video, cfg: ClientConfig, force: bool) -> bool:
    d = video_dir(v.id)
    podcast = v.id.startswith("pod:")  # epizoda z RSS: přímý odkaz na audio, bez yt-dlp
    if podcast:
        audio = extract_audio(v.source, d, direct=True)
        v.duration = probe(audio)["duration"]
    elif is_local(v.source):
        meta = probe(Path(v.source))
        v.duration = meta["duration"]
        v.title = v.title or Path(v.source).stem
    else:
        info = fetch_info(v.source, d)
        if info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
            log.info("%s je živý přenos / ještě nezpracovaný, zkusím později", v.id)
            return False
        v.title = info.get("title") or v.title
        v.duration = float(info.get("duration") or 0)
    if not force and v.duration and v.duration < cfg.sources.min_source_duration:
        v.status = VideoStatus.SKIPPED
        v.error = f"Příliš krátké ({v.duration:.0f} s)"
        _save(v)
        return False
    audio = extract_audio(v.source, d)
    t = transcribe(audio, d)
    v.language = t.language
    v.status = VideoStatus.TRANSCRIBED
    _save(v)
    return True


def _step_select(v: Video, cfg: ClientConfig, selector: str) -> None:
    d = video_dir(v.id)
    t = Transcript.model_validate_json((d / "transcript.json").read_text())
    heatmap = None
    if (d / "info.json").exists():
        heatmap = json.loads((d / "info.json").read_text()).get("heatmap")
    ideas = select_clips(t, cfg, v.title, v.duration, heatmap, selector)
    if not ideas:
        raise RuntimeError("Nenalezen žádný vhodný klip")
    with session() as s:
        for old in s.exec(select(Clip).where(Clip.video_id == v.id, Clip.status == ClipStatus.PLANNED)):
            s.delete(old)
        for i, idea in enumerate(ideas, 1):
            s.add(Clip(video_id=v.id, idx=i, start=idea.start, end=idea.end, score=idea.score,
                       hook_text=idea.hook_text, title=idea.title, description=idea.description,
                       hashtags_json=json.dumps(idea.hashtags, ensure_ascii=False)))
        v.status = VideoStatus.SELECTED
        s.add(v)
        s.commit()
    log.info("%s: vybráno %d klipů", v.id, len(ideas))


def _step_render(v: Video, cfg: ClientConfig) -> None:
    d = video_dir(v.id)
    t = Transcript.model_validate_json((d / "transcript.json").read_text())
    with session() as s:
        clips = list(s.exec(select(Clip).where(Clip.video_id == v.id, Clip.status == ClipStatus.PLANNED)
                            .order_by(Clip.idx)))
    for c in clips:
        src, offset = fetch_section(v.source, c.start, c.end, d / f"section_{c.idx}.mp4")
        out = render_clip(src, offset, c.start, c.end, t.words_between(c.start, c.end), cfg,
                          d / "clips" / f"klip_{c.idx}.mp4")
        c.file_path = str(out)
        c.status = ClipStatus.RENDERED
        _route_for_approval(c, cfg)
        _save(c)
        if src != Path(v.source):
            src.unlink(missing_ok=True)  # úsek už nepotřebujeme
    v.status = VideoStatus.DONE
    v.error = ""
    _save(v)
    notify.send(f"🎬 {cfg.name}: {len(clips)} klipů z „{v.title}“ hotovo")


def _with_tg(c: Clip, tg: dict) -> None:
    """Uloží ke klipu odkaz na zprávu v Telegramu (pro průběžné úpravy stavu)."""
    c.payload_json = json.dumps({**c.payload, "tg": tg}, ensure_ascii=False)


def _when(at, cfg: ClientConfig) -> str:
    from zoneinfo import ZoneInfo

    tz = cfg.publish.timezone
    local = at.astimezone(ZoneInfo(tz))
    prague = at.astimezone(ZoneInfo("Europe/Prague"))
    return f"{local:%a %-d. %-m. %H:%M} ({tz.split('/')[-1].replace('_', ' ')}) = {prague:%H:%M} Praha"


def _route_for_approval(c: Clip, cfg: ClientConfig) -> None:
    if cfg.approval == "telegram":
        caption = f"{cfg.name} #{c.id} ({c.duration:.0f} s, skóre {c.score})\n{c.title}\n{' '.join(c.hashtags)}"
        tg = notify.send_for_approval(c.id, Path(c.file_path), caption)
        thumb = c.payload.get("thumbnail")
        if tg and thumb and Path(thumb).exists():
            notify.send_photo(Path(thumb), f"🖼️ Miniatura k #{c.id} (nová: clipper thumbnail {c.id} --text \"…\")")
        if tg:
            _with_tg(c, tg)
            c.status = ClipStatus.AWAITING_APPROVAL
            return
        log.warning("Approval přes Telegram nastaven, ale Telegram chybí → klip čeká (clipper approve %s)", c.id)
        c.status = ClipStatus.AWAITING_APPROVAL
        return
    c.status = ClipStatus.APPROVED


# ---------------------------------------------------------------- explainer režim

def _step_scripts(v: Video, cfg: ClientConfig) -> None:
    """Nápady z epizody → původní scénáře (uložené jako klipy typu short)."""
    from clipper.explainer.scripts import ScriptPlan, filter_scripts, write_scripts

    d = video_dir(v.id)
    t = Transcript.model_validate_json((d / "transcript.json").read_text())
    cache = d / "scripts.json"  # placený výstup Claude – při pozdější chybě se nevolá znovu
    if cache.exists():
        raw = ScriptPlan.model_validate_json(cache.read_text()).scripts
    else:
        with session() as s:
            older = list(s.exec(
                select(Clip).join(Video).where(Video.client == cfg.name, Clip.kind == ClipKind.SHORT,
                                               Clip.video_id != v.id).order_by(Clip.created_at)))
        known = [c.payload.get("angle", "") for c in older]
        titles = [c.title for c in older if c.title and c.status != ClipStatus.REJECTED]
        kind = "book" if v.id.startswith("book:") else "podcast"
        raw = write_scripts(t, cfg, v.title, [a for a in known if a], kind=kind, recent_titles=titles)
        cache.write_text(ScriptPlan(scripts=raw).model_dump_json(indent=1))
    scripts = filter_scripts(raw, t, cfg)
    if not scripts:
        raise RuntimeError("Žádný scénář neprošel kontrolou kvality/originality")
    backgrounds = rotation(cfg.explainer.experiments.background, len(scripts))
    with session() as s:
        for old in s.exec(select(Clip).where(Clip.video_id == v.id, Clip.status == ClipStatus.PLANNED)):
            s.delete(old)
        for i, sc in enumerate(scripts, 1):
            payload = {**sc.model_dump(), "source_title": source_label(v), "source_url": public_source_url(v)}
            exp = {"hook": sc.hook_style} if sc.hook_style else {}
            if backgrounds:
                exp["background"] = backgrounds[i - 1]
            if sc.ending:
                exp["ending"] = sc.ending
            if exp:
                payload["exp"] = exp  # varianty experimentů (vyhodnocení v panelu → Experimenty)
            s.add(Clip(video_id=v.id, idx=i, kind=ClipKind.SHORT, start=sc.source_ts, end=sc.source_ts,
                       score=sc.score, hook_text=sc.lines[0].text, title=sc.title,
                       description=sc.description, hashtags_json=json.dumps(sc.hashtags, ensure_ascii=False),
                       payload_json=json.dumps(payload, ensure_ascii=False)))
        v.status = VideoStatus.SELECTED
        s.add(v)
        s.commit()
    log.info("%s: %d scénářů", v.id, len(scripts))


def public_source_url(v: Video) -> str:
    """Odkaz na zdroj vhodný do popisku: stránka epizody / video; nikdy MP3 ani lokální cesta."""
    if v.page_url:
        return v.page_url
    if v.id.startswith(("pod:", "file:", "book:")):
        return ""
    return v.source


def source_label(v: Video) -> str:
    return f"{v.title} (public domain)" if v.id.startswith("book:") else v.title


def explainer_description(desc: str, sources: list[tuple[str, str]], credits: list[str],
                          gameplay_credits: list[str] | None = None) -> str:
    """Popisek s uvedením zdroje nápadu a AI hlasu (transparentnost + pravidla platforem).

    Kredity gameplaye vyžaduje licence (CC BY), proto se nikdy nezkracují.
    """
    src = "\n".join(f"Idea inspired by: {t}" + (f" – {u}" if u else "") for t, u in sources if t)
    foot = "Narration: AI voice." + (f" Stock footage: {', '.join(credits[:6])}." if credits else "")
    foot = "\n".join([foot, *(gameplay_credits or [])])
    return "\n\n".join(x for x in [desc, src, foot] if x)


def _step_explainer_render(v: Video, cfg: ClientConfig) -> None:
    from clipper.explainer.produce import produce

    d = video_dir(v.id)
    with session() as s:
        clips = list(s.exec(select(Clip).where(Clip.video_id == v.id, Clip.status == ClipStatus.PLANNED)
                            .order_by(Clip.idx)))
    for c in clips:
        p = c.payload
        # smyčka: žádná mluvená výzva na konci (prozradila by konec), výzva jde jen do popisku
        loop = (p.get("exp") or {}).get("ending") == "loop"
        # varianta pozadí platí, jen dokud experiment běží (po jeho ukončení přerender použije výchozí)
        bg = (p.get("exp") or {}).get("background")
        bg = bg if bg in cfg.explainer.experiments.background else None
        cta = [] if loop else [cfg.explainer.cta]
        lines = [ln["text"] for ln in p["lines"]] + cta
        broll = [ln["broll"] for ln in p["lines"]] + [p["lines"][-1]["broll"]] * len(cta)
        res = produce(lines, broll, cfg, d / "shorts" / f"short_{c.idx}.mp4", title=c.title, seed=c.id or 0,
                      gameplay_hint=p.get("gameplay"), background=bg,
                      emphasis=[ln.get("emphasis") or [] for ln in p["lines"]] + [[]] * len(cta),
                      graphics=[ln.get("graphic") for ln in p["lines"]] + [None] * len(cta), loop=loop)
        c.file_path = str(res.file)
        c.end = c.start + res.duration
        desc = p.get("description", "")
        if loop and cfg.explainer.cta:
            desc = f"{desc}\n\n{cfg.explainer.cta}".strip()
        c.description = explainer_description(desc, [(source_label(v), public_source_url(v))], res.credits,
                                              res.gameplay_credits)
        extra = {"voice": res.voice, "gameplay": res.gameplay_segment, "music": res.music, "sfx": res.sfx}
        if "instagram" in cfg.publish.platforms:
            try:  # cover pro mřížku profilu na Instagramu (zdarma, bez Claude)
                from clipper.explainer.thumbnail import make_cover

                extra["cover"] = str(make_cover(cfg, res.clean_frame, res.file, c.title))
            except Exception:  # noqa: BLE001 – bez coveru vybere snímek Instagram
                log.exception("Cover pro klip #%s selhal", c.id)
        c.payload_json = json.dumps({**p, **extra}, ensure_ascii=False)
        c.status = ClipStatus.RENDERED
        _route_for_approval(c, cfg)
        _save(c)
    v.status = VideoStatus.DONE
    v.error = ""
    _save(v)
    notify.send(f"🎙️ {cfg.name}: {len(clips)} shortů z nápadů „{v.title}“ hotovo")


def maybe_build_longforms() -> None:
    """Jednou týdně (v nastavený den) sestaví long-form pro kanály v režimu explainer."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from clipper.explainer.longform import build_longform

    for cfg in load_clients().values():
        lf = cfg.explainer.longform
        if cfg.mode != "explainer" or not lf.enabled:
            continue
        if datetime.now(ZoneInfo(cfg.publish.timezone)).weekday() != lf.weekday or budget_paused():
            continue
        try:
            clip = build_longform(cfg)
        except Exception as e:  # noqa: BLE001
            log.exception("Long-form %s selhal", cfg.name)
            notify.send(f"❌ {cfg.name}: long-form selhal: {e}"[:600])
            continue
        if clip:
            _route_for_approval(clip, cfg)
            _save(clip)
            notify.send(f"🎬 {cfg.name}: long-form „{clip.title}“ ({clip.duration / 60:.1f} min) hotovo")


def maybe_build_wiki() -> None:
    """Ve vybrané dny (explainer.wiki.weekdays) vyrobí dlouhé video z článku Wikipedie."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from clipper.explainer.wiki import build_wiki_longform

    for cfg in load_clients().values():
        wc = cfg.explainer.wiki
        if cfg.mode != "explainer" or not wc.enabled:
            continue
        if datetime.now(ZoneInfo(cfg.publish.timezone)).weekday() not in wc.weekdays or budget_paused():
            continue
        try:
            clip = build_wiki_longform(cfg)
        except Exception as e:  # noqa: BLE001
            log.exception("Wiki long-form %s selhal", cfg.name)
            notify.send(f"❌ {cfg.name}: wiki long-form selhal: {e}"[:600])
            continue
        if clip:
            _route_for_approval(clip, cfg)
            _save(clip)
            notify.send(f"🎬 {cfg.name}: wiki long-form „{clip.title}“ ({clip.duration / 60:.1f} min) hotovo")


def process_video(video_id: str, selector: str = "auto", force: bool = False) -> None:
    with session() as s:
        v = s.get(Video, video_id)
    if v is None:
        raise KeyError(video_id)
    with costs.context(v.client, v.id):  # všechny náklady se připíšou kanálu a zdroji
        _process_video(v, selector, force)


def _process_video(v: Video, selector: str, force: bool) -> None:
    video_id = v.id
    cfg = get_client(v.client)
    try:
        if v.status == VideoStatus.DISCOVERED and not _step_transcribe(v, cfg, force):
            return
        explainer = cfg.mode == "explainer"
        if v.status == VideoStatus.TRANSCRIBED:
            _step_scripts(v, cfg) if explainer else _step_select(v, cfg, selector)
        if v.status == VideoStatus.SELECTED:
            _step_explainer_render(v, cfg) if explainer else _step_render(v, cfg)
    except Exception as e:  # noqa: BLE001 – chybu uložíme a zkusíme později
        log.exception("Zpracování %s selhalo", video_id)
        v.attempts += 1
        v.error = f"{type(e).__name__}: {e}"[:2000]
        v.updated_at = utcnow()
        if v.attempts >= MAX_ATTEMPTS:
            v.status = VideoStatus.FAILED
            notify.send(f"❌ {v.client}: video „{v.title or v.source}“ selhalo: {v.error[:500]}")
        _save(v)
        raise


def reset_video(video_id: str, from_step: str = "auto") -> Video:
    """Připraví zdroj ke zpracování znovu (od kroku). Zpracuje ho worker nebo volající.

    from_step: auto | transcribe | select | render
    """
    with session() as s:
        v = s.get(Video, video_id)
        if v is None:
            raise KeyError(video_id)
        if from_step == "transcribe" and v.id.startswith(("book:", "wiki:", "comp:")):
            from_step = "select"  # text je hotový, přepis se nedělá
        v.attempts, v.error = 0, ""
        if from_step in ("transcribe", "select"):
            # Nový výběr: staré nepublikované klipy a jejich naplánované posty pryč.
            for c in s.exec(select(Clip).where(Clip.video_id == v.id, Clip.status != ClipStatus.PUBLISHED)):
                for p in s.exec(select(Post).where(Post.clip_id == c.id)):
                    s.delete(p)
                s.delete(c)
            (video_dir(v.id) / "scripts.json").unlink(missing_ok=True)
        if from_step == "transcribe":
            (video_dir(v.id) / "transcript.json").unlink(missing_ok=True)
        if from_step == "transcribe" or (from_step == "auto" and v.status in (VideoStatus.FAILED, VideoStatus.SKIPPED)):
            v.status = VideoStatus.DISCOVERED
        elif from_step == "select":
            v.status = VideoStatus.TRANSCRIBED
        elif from_step == "render":
            v.status = VideoStatus.SELECTED
            for c in s.exec(select(Clip).where(Clip.video_id == v.id, Clip.status != ClipStatus.PUBLISHED)):
                c.status = ClipStatus.PLANNED
                s.add(c)
        v.updated_at = utcnow()
        s.add(v)
        s.commit()
        return v


def retry_post(post_id: int) -> Post:
    """Selhaný upload znovu do fronty (hned, se zachovaným Idempotency-Key)."""
    with session() as s:
        p = s.get(Post, post_id)
        if p is None:
            raise KeyError(post_id)
        p.status, p.attempts, p.error = PostStatus.SCHEDULED, 0, ""
        p.scheduled_at = utcnow()
        c = s.get(Clip, p.clip_id)
        c.status = ClipStatus.SCHEDULED
        s.add(p)
        s.add(c)
        s.commit()
        return p


def heartbeat() -> None:
    kv_set("worker_heartbeat", utcnow().isoformat())


def budget_paused() -> bool:
    """Po překročení měsíčního rozpočtu (config/costs.yaml) se nová videa nevyrábějí."""
    cfg = costs.config()
    if not (cfg.pause_on_budget and costs.over_budget()):
        return False
    today = utcnow().date().isoformat()
    if kv_get("budget_paused_notified") != today:
        kv_set("budget_paused_notified", today)
        notify.send(f"⛔ Rozpočet {cfg.budget_monthly_czk:,.0f} Kč na tento měsíc je vyčerpaný – výroba nových "
                    f"videí je pozastavená (publikace schválených pokračuje). Změna: config/costs.yaml"
                    .replace(",", " "))
    log.warning("Rozpočet vyčerpán – výroba pozastavena")
    return True


def costs_job() -> None:
    """Týdenní souhrn nákladů (neděle večer) a jednorázové varování při překročení rozpočtu."""
    from zoneinfo import ZoneInfo
    from datetime import datetime

    now = datetime.now(ZoneInfo("Europe/Prague"))
    y, w, _ = now.isocalendar()
    if now.weekday() == 6 and now.hour >= 20 and kv_get("costs_week") != f"{y}-{w}":
        kv_set("costs_week", f"{y}-{w}")
        notify.send(costs.weekly_summary())
    cfg = costs.config()
    if cfg.budget_monthly_czk and not cfg.pause_on_budget and costs.over_budget():
        today = now.date().isoformat()
        if kv_get("budget_warned") != today:
            kv_set("budget_warned", today)
            notify.send(f"⚠️ Měsíční rozpočet {cfg.budget_monthly_czk:,.0f} Kč překročen.\n".replace(",", " ")
                        + costs.weekly_summary())


def process_queue(selector: str = "auto") -> int:
    """Zpracuje všechna čekající videa (s backoffem po chybách). Vrací počet zpracovaných."""
    if budget_paused():
        return 0
    now = utcnow()
    with session() as s:
        pending = list(s.exec(select(Video).where(Video.status.in_(
            [VideoStatus.DISCOVERED, VideoStatus.TRANSCRIBED, VideoStatus.SELECTED])).order_by(Video.created_at)))
    done = 0
    for v in pending:
        if v.attempts and now - v.updated_at < timedelta(minutes=5 * 2 ** v.attempts):
            continue
        try:
            process_video(v.id, selector)
            done += 1
        except Exception:  # noqa: BLE001 – už zalogováno, pokračujeme dalším videem
            pass
    return done


# ---------------------------------------------------------------- schvalování

def set_decision(clip_id: int, approve: bool) -> Clip:
    with session() as s:
        c = s.get(Clip, clip_id)
        if c is None:
            raise KeyError(clip_id)
        if c.status in (ClipStatus.AWAITING_APPROVAL, ClipStatus.RENDERED, ClipStatus.REJECTED):
            c.status = ClipStatus.APPROVED if approve else ClipStatus.REJECTED
            s.add(c)
            s.commit()
        elif not approve and c.status in (ClipStatus.APPROVED, ClipStatus.SCHEDULED):
            # zamítnutí už naplánovaného klipu: zrušit posty, které ještě neodešly
            posts = list(s.exec(select(Post).where(Post.clip_id == c.id)))
            if all(p.status in (PostStatus.SCHEDULED, PostStatus.FAILED) for p in posts):
                for p in posts:
                    s.delete(p)
                c.status = ClipStatus.REJECTED
                s.add(c)
                s.commit()
            else:
                log.warning("Klip #%s už se odesílá / vyšel – zamítnutí nic nezmění", c.id)
        return c


def decide(clip_id: int, approve: bool, tg: dict | None = None) -> Clip:
    """Schválení / zamítnutí (z Telegramu i z CLI) + úprava zprávy v Telegramu."""
    c = set_decision(clip_id, approve)
    with session() as s:
        c = s.get(Clip, clip_id)
        if tg and tg.get("message_id") and not c.payload.get("tg"):
            _with_tg(c, tg)  # klipy poslané dřív, než se zprávy ukládaly
            s.add(c)
            s.commit()
        video = s.get(Video, c.video_id)
    cfg = get_client(video.client)
    if c.status == ClipStatus.REJECTED:
        line = "❌ Zahozeno"
    elif c.status == ClipStatus.APPROVED:
        line = "✅ Schváleno – " + ("čeká na volný slot" if cfg.publish.enabled
                                    else "publikace je vypnutá (publish.enabled: false)")
    else:
        line = f"ℹ️ Stav: {c.status}"
    notify.update_status(c.payload.get("tg"), line)
    return c


def handle_telegram_decisions() -> None:
    offset = int(kv_get("tg_offset", "0") or 0)
    decisions, new_offset = notify.poll_decisions(offset)
    for action, cid, msg in decisions:
        try:
            decide(cid, action == "approve", msg)
        except KeyError:
            log.warning("Telegram: neznámý klip %s", cid)
    if new_offset != offset:
        kv_set("tg_offset", str(new_offset))


# ---------------------------------------------------------------- plánování a publikace

def schedule_approved() -> int:
    """Schváleným klipům přidělí sloty podle rozvrhu klienta."""
    created = 0
    for cfg in load_clients().values():
        if not cfg.publish.enabled:
            continue
        with session() as s:
            clips = list(s.exec(
                select(Clip).join(Video).where(Video.client == cfg.name, Clip.status == ClipStatus.APPROVED)
                .order_by(Clip.created_at, Clip.score.desc())))
            if not clips:
                continue
            recent = list(s.exec(select(Post, Clip).join(Clip, Post.clip_id == Clip.id).where(
                Post.client == cfg.name, Post.scheduled_at >= utcnow() - timedelta(days=1))))
            shorts = [c for c in clips if c.kind != ClipKind.LONGFORM]
            longs = [c for c in clips if c.kind == ClipKind.LONGFORM]
            taken_s = [p.scheduled_at for p, c in recent if c.kind != ClipKind.LONGFORM]
            taken_l = [p.scheduled_at for p, c in recent if c.kind == ClipKind.LONGFORM]
            long_cfg = cfg.publish.model_copy(update={
                "slots": [cfg.explainer.longform.publish_time], "max_per_day": 1})
            pairs = list(zip(shorts, next_slots(cfg.publish, taken_s, len(shorts)))) + \
                list(zip(longs, next_slots(long_cfg, taken_l, len(longs))))
            for c, at in pairs:
                s.add(Post(clip_id=c.id, client=cfg.name, scheduled_at=at,
                           request_id=f"clip-{c.id}-{uuid.uuid4().hex[:8]}"))
                c.status = ClipStatus.SCHEDULED
                s.add(c)
                created += 1
            s.commit()
        for c, at in pairs:
            notify.update_status(c.payload.get("tg"), f"✅ Schváleno – vyjde {_when(at, cfg)}")
    return created


def publish_due() -> int:
    """Odešle příspěvky, jejichž čas nastal."""
    sent = 0
    with session() as s:
        due = list(s.exec(select(Post).where(Post.status == PostStatus.SCHEDULED, Post.scheduled_at <= utcnow())))
    for p in due:
        with session() as s:
            c = s.get(Clip, p.clip_id)
        cfg = get_client(p.client)
        if not cfg.publish.enabled:  # vypnutý kanál: naplánované posty počkají (neodejde nic)
            continue
        try:
            thumb, cover = c.payload.get("thumbnail"), c.payload.get("cover")
            resp = upload_post.upload(Path(c.file_path), cfg.publish, c.title, c.description, c.hashtags,
                                      p.request_id, kind=c.kind, thumbnail=Path(thumb) if thumb else None,
                                      cover=Path(cover) if cover else None)
            p.request_id = resp.get("request_id") or p.request_id
            p.response = json.dumps(resp, ensure_ascii=False)[:4000]
            p.status = PostStatus.UPLOADING
            sent += 1
        except Exception as e:  # noqa: BLE001
            log.exception("Publikace postu %s selhala", p.id)
            p.attempts += 1
            p.error = str(e)[:2000]
            if p.attempts >= MAX_ATTEMPTS:
                p.status = PostStatus.FAILED
                c.status = ClipStatus.FAILED
                _save(c)
                notify.send(f"❌ {p.client}: publikace klipu #{c.id} selhala: {p.error[:500]}")
                notify.update_status(c.payload.get("tg"), "⚠️ Publikace selhala")
            else:
                p.scheduled_at = utcnow() + timedelta(minutes=10 * p.attempts)
        _save(p)
    return sent


def _post_link(r: dict, long: bool = False) -> str:
    """Odkaz na příspěvek; u soukromých videí Upload-Post vrací jen text → složit z ID."""
    url = r.get("post_url") or r.get("url") or ""
    if url.startswith("http"):
        return url
    if r.get("platform") == "youtube" and r.get("platform_post_id"):
        vid = r["platform_post_id"]
        return f"https://youtube.com/watch?v={vid}" if long else f"https://youtube.com/shorts/{vid}"
    return ""


def check_uploads() -> None:
    """Dotáhne výsledek async uploadů z agregátoru."""
    with session() as s:
        uploading = list(s.exec(select(Post).where(Post.status == PostStatus.UPLOADING)))
    for p in uploading:
        try:
            st = upload_post.status(p.request_id)
        except Exception as e:  # noqa: BLE001
            log.warning("Stav uploadu %s nezjištěn: %s", p.request_id, e)
            continue
        state = st.get("status")
        if state not in ("completed", "failed", "not_found"):
            continue
        with session() as s:
            c = s.get(Clip, p.clip_id)
        p.response = json.dumps(st, ensure_ascii=False)[:4000]
        results = st.get("results") or []
        failed = [r.get("platform", "?") for r in results if r.get("success") is False and not r.get("skipped")]
        if state == "completed":
            p.status = PostStatus.PUBLISHED
            c.status = ClipStatus.PUBLISHED
            long = c.kind == ClipKind.LONGFORM
            urls = [_post_link(r, long) for r in results if _post_link(r, long)]
            msg = f"✅ {p.client}: klip #{c.id} „{c.title}“ publikován"
            notify.send("\n".join([msg, *urls] + ([f"⚠️ selhalo: {', '.join(failed)}"] if failed else [])))
            notify.update_status(c.payload.get("tg"), "🚀 Publikováno" + (f": {urls[0]}" if urls else ""))
        else:
            p.status = PostStatus.FAILED
            c.status = ClipStatus.FAILED
            p.error = st.get("message", state)
            notify.send(f"❌ {p.client}: upload klipu #{c.id} selhal: {p.error}")
            notify.update_status(c.payload.get("tg"), f"⚠️ Upload selhal: {p.error}"[:200])
        _save(p)
        _save(c)
