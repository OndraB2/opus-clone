"""Týdenní dlouhé video (5–10 min, 16:9) z nejlepších nápadů kanálu za poslední dny."""

from __future__ import annotations

import json
import logging
from datetime import timedelta

from pydantic import BaseModel, Field

from clipper import claude
from clipper.config import ClientConfig
from clipper.db import Clip, ClipKind, ClipStatus, Video, VideoStatus, select, session, utcnow
from clipper.download import video_dir
from clipper.explainer.produce import produce
from clipper.explainer.scripts import Line
from clipper.explainer.thumbnail import make_thumbnail

log = logging.getLogger(__name__)


class Chapter(BaseModel):
    title: str = Field(description="Chapter title for the YouTube chapter list, max 40 characters")
    lines: list[Line]


class LongScript(BaseModel):
    title: str = Field(description="YouTube title, max 70 characters: concrete outcome + unexpected twist, "
                                   "curiosity-driven but honest")
    description: str = Field(description="2-4 sentence video description (no chapter list)")
    hashtags: list[str] = Field(description="3-5 hashtags including #")
    intro: list[Line] = Field(description="Hook that pays off the title + stakes + central question, "
                                          "3-6 sentences, under ~90 words")
    chapters: list[Chapter]
    outro: list[Line] = Field(description="Calm, slower wrap-up with the key lesson, then a one-sentence "
                                          "subscribe call-to-action")


# Společná pravidla pro dlouhá videa (týdenní kompilace i wiki dokumenty): zabalení a udržení pozornosti
LONG_CRAFT = """
Title (the click):
- Max 70 characters. Combine a specific, concrete outcome with an unexpected twist or contradiction \
("I found the cheapest 911 GT3, but nobody wants it"). Curiosity gap, but honest: the video must \
deliver it. Never a keyword list ("Business Startup Money Tips 2026") - that fails on the home feed.
- The thumbnail gets 2-4 separate words, so the title carries the context and the "why".

Intro (the first 5-8 seconds decide whether viewers stay):
- Sentence 1 immediately pays off the title: open on the most dramatic moment, paradox or number - \
no greetings, no "in this video", no channel talk, no background history first.
- Within the first 3 sentences state the stakes (what was at risk / what the viewer gains) and the one \
central question the video answers. The whole intro stays under ~90 words (~35 seconds).

Structure (no natural exit point):
- End every chapter except the last with one short teaser line that opens the next question or \
tension, then pay it off in the next chapter. A chapter ending must never sound like the video's end.
- Around two thirds through, add a setback, twist or complication that raises the stakes again.
- Cut filler: no repeated points, no throat-clearing transitions ("Now, let's talk about...").

Outro: once the central question is answered, slow down - 3-5 calm, short sentences that let the \
payoff land - then a single-sentence subscribe call-to-action at the very end."""

SYSTEM = """You are the head writer of a faceless YouTube channel. You turn a set of short-video \
ideas into one cohesive long-form narrated video (8-10 minutes, 1100-1400 words total).

Rules:
- Original wording only; the ideas came from podcasts, so explain them in your own words, \
add context, concrete examples and practical takeaways. Never quote at length.
- Pick the single most intriguing idea (or the thread connecting them) as the video's central question.
- One chapter per idea, in the most compelling order (strongest idea first after the intro).
- Short spoken sentences. Each sentence gets 3 literal stock-footage search terms for what that sentence \
shows (1-3 words, no brand or person names, last one a safe generic fallback - see the `broll` field).
- Add a `lower_third` (name + role/year) the first time a key person or company appears - at most 4.
- Mark 0-2 emphasis words per sentence. Add an animated `graphic` (counter / compare / timeline) to at \
most one sentence per chapter, only for real numbers or dates from the ideas - never invented.
- Outro: tie the ideas together into one lesson.""" + LONG_CRAFT


def _week_id(cfg: ClientConfig) -> str:
    y, w, _ = utcnow().isocalendar()
    return f"comp:{cfg.name}:{y}-W{w:02d}"


def _fmt(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def build_longform(cfg: ClientConfig, force: bool = False) -> Clip | None:
    from clipper import costs

    with costs.context(cfg.name, "build_longform"):
        return _build_longform(cfg, force)


def _build_longform(cfg: ClientConfig, force: bool = False) -> Clip | None:
    lf = cfg.explainer.longform
    vid = _week_id(cfg)
    with session() as s:
        if s.get(Video, vid) and not force:
            log.info("Long-form %s už existuje", vid)
            return None
        since = utcnow() - timedelta(days=14)
        shorts = [c for c in s.exec(
            select(Clip).join(Video).where(Video.client == cfg.name, Clip.kind == ClipKind.SHORT,
                                           Clip.created_at >= since)
            .order_by(Clip.score.desc()))
            if c.status not in (ClipStatus.REJECTED, ClipStatus.FAILED) and "longform_id" not in c.payload]
    picked = shorts[:lf.ideas]
    if len(picked) < 3:
        log.info("Long-form %s: málo nápadů (%d), přeskakuji", cfg.name, len(picked))
        return None

    ideas = []
    for c in picked:
        p = c.payload
        ideas.append(f"## {p.get('title')}\nIdea: {p.get('angle')}\nShort script: "
                     + " ".join(line["text"] for line in p.get("lines", [])))
    user = (f"Write the long-form video in {cfg.explainer.language} from these {len(ideas)} ideas"
            f"{f' (channel niche: {cfg.explainer.niche})' if cfg.explainer.niche else ''}:\n\n"
            + "\n\n".join(ideas))
    script = claude.parse(SYSTEM, user, LongScript, label="long-form scénář")

    sources = sorted({(c.payload.get("source_title", ""), c.payload.get("source_url", "")) for c in picked})
    src_txt = "\n".join(f"• {t}" + (f" – {u}" if u and not u.endswith(".mp3") and ".mp3?" not in u else "")
                        for t, u in sources if t)
    clip = render_long(cfg, vid, script, "Ideas inspired by:\n" + src_txt if src_txt else "",
                       score=max(c.score for c in picked))
    with session() as s:
        for c in picked:  # nápady použité v kompilaci už znovu nepoužívat
            c.payload_json = json.dumps({**c.payload, "longform_id": vid})
            s.add(c)
        s.commit()
    return clip


def _stills(lines: list[Line], photos: list) -> list[tuple[str, str] | None]:
    """Fotky z Commons k větám podle ID od Claude (každá nejvýš dvakrát, stahují se jen použité)."""
    from clipper.explainer.commons import download

    by_id = {p.id: p for p in photos or []}
    used: dict[str, int] = {}
    paths: dict[str, object] = {}
    out: list[tuple[str, str] | None] = []
    for ln in lines:
        p = by_id.get((ln.photo or "").strip().upper())
        if not p or used.get(p.id, 0) >= 2:
            out.append(None)
            continue
        if p.id not in paths:
            paths[p.id] = download(p)
        if not paths[p.id]:
            out.append(None)
            continue
        used[p.id] = used.get(p.id, 0) + 1
        out.append((str(paths[p.id]), p.credit))
    return out


def render_long(cfg: ClientConfig, vid: str, script: LongScript, sources_block: str, score: int,
                photos: list | None = None) -> Clip:
    """Společný render dlouhého videa: kapitoly → hlas → záběry 16:9 → popisek s kapitolami → klip.

    photos: fotky z Wikimedia Commons (commons.Photo), na které se scénář odkazuje polem `photo`.
    """
    lines: list[Line] = list(script.intro)
    chapter_starts = [("Intro", 0)]
    for ch in script.chapters:
        chapter_starts.append((ch.title, len(lines)))
        lines.extend(ch.lines)
    chapter_starts.append(("Wrap-up", len(lines)))
    lines.extend(script.outro)

    with session() as s:
        video = s.get(Video, vid) or Video(id=vid, client=cfg.name, source="compilation")
        video.title, video.status, video.language = script.title, VideoStatus.DONE, cfg.explainer.language
        s.add(video)
        s.commit()

    out = video_dir(vid) / "longform.mp4"
    res = produce([ln.text for ln in lines], [ln.broll for ln in lines], cfg, out,
                  landscape=True, seed=abs(hash(vid)) % 1000, emphasis=[ln.emphasis for ln in lines],
                  graphics=[ln.graphic.model_dump() if ln.graphic else None for ln in lines],
                  stills=_stills(lines, photos), chapters=[(i, t) for t, i in chapter_starts[1:-1]],
                  lower_thirds=[ln.lower_third.model_dump() if ln.lower_third else None for ln in lines])

    chapters = "\n".join(f"{_fmt(res.line_times[i][0])} {title}" for title, i in chapter_starts)
    credits = f"Stock footage: {', '.join(res.credits[:8])}" if res.credits else ""
    photo_block = ("Photos (Wikimedia Commons):\n" + "\n".join(f"• {c}" for c in res.photo_credits)
                   if res.photo_credits else "")
    parts = [script.description, "Chapters:\n" + chapters, sources_block, photo_block,
             "\n".join(["Narration: AI voice. " + credits, *res.gameplay_credits])]
    description = "\n\n".join(x for x in parts if x)
    if len(description) > 4900 and photo_block:  # limit YouTube 5000 znaků → kredity bez odkazů
        parts[3] = "Photos (Wikimedia Commons):\n" + "\n".join(
            f"• {c.rsplit(' – ', 1)[0]}" for c in res.photo_credits)
        description = "\n\n".join(x for x in parts if x)[:4990]

    payload = {**script.model_dump(), "music": res.music}
    if cfg.explainer.thumbnail.enabled:
        try:
            payload["thumbnail"] = str(make_thumbnail(cfg, out, script.title, script.description))
        except Exception:  # noqa: BLE001 – bez miniatury video vyjde i tak (YouTube vybere snímek)
            log.exception("Miniatura pro %s selhala", vid)
    with session() as s:
        clip = Clip(video_id=vid, idx=1, kind=ClipKind.LONGFORM, start=0, end=res.duration,
                    score=score, title=script.title, description=description,
                    hashtags_json=json.dumps(script.hashtags), file_path=str(out),
                    payload_json=json.dumps(payload), status=ClipStatus.RENDERED)
        s.add(clip)
        s.commit()
        s.refresh(clip)
    log.info("Long-form %s: %.0f s, %d kapitol", vid, res.duration, len(script.chapters))
    return clip
