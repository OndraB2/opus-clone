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

from clipper import notify
from clipper.config import ClientConfig, get_client, load_clients
from clipper.db import (Clip, ClipStatus, Post, PostStatus, Video, VideoStatus, kv_get, kv_set,
                        select, session, utcnow)
from clipper.download import extract_audio, fetch_info, fetch_section, is_local, probe, video_dir
from clipper.ingest import folder, youtube_rss
from clipper.publish import upload_post
from clipper.publish.schedule import next_slots
from clipper.render import render_clip
from clipper.select import select_clips
from clipper.transcribe import Transcript, transcribe

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3


# ---------------------------------------------------------------- ingest

def poll_sources() -> int:
    new = 0
    for cfg in load_clients().values():
        new += youtube_rss.poll(cfg) + folder.poll(cfg)
    return new


# ---------------------------------------------------------------- video → klipy

def _save(obj) -> None:
    with session() as s:
        s.add(obj)
        s.commit()


def _step_transcribe(v: Video, cfg: ClientConfig, force: bool) -> bool:
    d = video_dir(v.id)
    if is_local(v.source):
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


def _route_for_approval(c: Clip, cfg: ClientConfig) -> None:
    if cfg.approval == "telegram":
        caption = f"{cfg.name} #{c.id} ({c.duration:.0f} s, skóre {c.score})\n{c.title}\n{' '.join(c.hashtags)}"
        if notify.send_for_approval(c.id, Path(c.file_path), caption):
            c.status = ClipStatus.AWAITING_APPROVAL
            return
        log.warning("Approval přes Telegram nastaven, ale Telegram chybí → klip čeká (clipper approve %s)", c.id)
        c.status = ClipStatus.AWAITING_APPROVAL
        return
    c.status = ClipStatus.APPROVED


def process_video(video_id: str, selector: str = "auto", force: bool = False) -> None:
    with session() as s:
        v = s.get(Video, video_id)
    if v is None:
        raise KeyError(video_id)
    cfg = get_client(v.client)
    try:
        if v.status == VideoStatus.DISCOVERED and not _step_transcribe(v, cfg, force):
            return
        if v.status == VideoStatus.TRANSCRIBED:
            _step_select(v, cfg, selector)
        if v.status == VideoStatus.SELECTED:
            _step_render(v, cfg)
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


def process_queue(selector: str = "auto") -> int:
    """Zpracuje všechna čekající videa (s backoffem po chybách). Vrací počet zpracovaných."""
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
        return c


def handle_telegram_decisions() -> None:
    offset = int(kv_get("tg_offset", "0") or 0)
    decisions, new_offset = notify.poll_decisions(offset)
    for action, cid in decisions:
        try:
            set_decision(cid, action == "approve")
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
            taken = [p.scheduled_at for p in s.exec(
                select(Post).where(Post.client == cfg.name, Post.scheduled_at >= utcnow() - timedelta(days=1)))]
            slots = next_slots(cfg.publish, taken, len(clips))
            for c, at in zip(clips, slots):
                s.add(Post(clip_id=c.id, client=cfg.name, scheduled_at=at,
                           request_id=f"clip-{c.id}-{uuid.uuid4().hex[:8]}"))
                c.status = ClipStatus.SCHEDULED
                s.add(c)
                created += 1
            s.commit()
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
        try:
            resp = upload_post.upload(Path(c.file_path), cfg.publish, c.title, c.description, c.hashtags,
                                      p.request_id)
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
            else:
                p.scheduled_at = utcnow() + timedelta(minutes=10 * p.attempts)
        _save(p)
    return sent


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
            urls = [r.get("post_url") or r.get("url") for r in results if r.get("post_url") or r.get("url")]
            msg = f"✅ {p.client}: klip #{c.id} „{c.title}“ publikován"
            notify.send("\n".join([msg, *urls] + ([f"⚠️ selhalo: {', '.join(failed)}"] if failed else [])))
        else:
            p.status = PostStatus.FAILED
            c.status = ClipStatus.FAILED
            p.error = st.get("message", state)
            notify.send(f"❌ {p.client}: upload klipu #{c.id} selhal: {p.error}")
        _save(p)
        _save(c)
