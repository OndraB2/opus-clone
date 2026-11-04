"""Claude: z přepisu epizody vybere nápady a napíše k nim původní scénáře shortů."""

from __future__ import annotations

import logging
import re

from pydantic import BaseModel, Field

from clipper import claude
from clipper.config import ClientConfig
from clipper.transcribe import Transcript

log = logging.getLogger(__name__)


class Line(BaseModel):
    text: str = Field(description="One spoken sentence of the narration")
    broll: list[str] = Field(description="2-3 concrete visual stock-footage search terms in English, "
                                         "e.g. 'warehouse robots', 'city traffic night'")


class Script(BaseModel):
    angle: str = Field(description="The core idea in one short sentence (used for deduplication)")
    title: str = Field(description="Curiosity-driven video title, max 70 characters, no clickbait lies")
    lines: list[Line] = Field(description="Narration sentences in order; the first sentence is the hook")
    description: str = Field(description="Post description, 1-3 sentences")
    hashtags: list[str] = Field(description="3-6 hashtags including #")
    source_ts: float = Field(description="Second in the episode where the idea is discussed")
    score: int = Field(description="Honest estimate of how compelling the short is, 1-100")


class ScriptPlan(BaseModel):
    scripts: list[Script]


SYSTEM = """You are a head writer for a faceless short-form video channel (YouTube Shorts, \
TikTok, Instagram Reels). You read podcast transcripts and turn the best IDEAS into ORIGINAL \
narrated scripts. You never retell the episode and never copy its wording.

Originality rules (hard requirements):
- Write everything in your own words. Never reuse more than 6 consecutive words from the transcript.
- Do not impersonate or quote the guest at length; you may attribute an idea briefly \
("one founder argues…", or by name if helpful), but the script is your own explanation.
- Add value: context, a concrete example, a number, a counter-intuitive takeaway or a practical lesson.
- Facts must be accurate; if the transcript contains a claim you cannot verify, frame it as the \
speaker's opinion.

Script craft:
- 100-130 words total (~40-52 seconds spoken). Never exceed 135 words.
- Sentence 1 is the hook: a bold, specific, curiosity-creating statement or question. No greetings, \
no "In this video".
- Short, punchy spoken sentences; one idea per sentence; build tension, then pay it off.
- End with a satisfying conclusion or lesson (a call-to-action is added separately - do not write one).
- For every sentence give 2-3 concrete, filmable stock-footage search terms (objects, places, \
actions - not abstract words like "success").
- Each script must stand alone and cover a different idea."""


def _transcript_text(t: Transcript) -> str:
    return "\n".join(f"[{sg.s:.0f}] {sg.text}" for sg in t.segments)


def write_scripts(t: Transcript, cfg: ClientConfig, episode_title: str,
                  known_angles: list[str]) -> list[Script]:
    ex = cfg.explainer
    count = ex.shorts_per_episode
    avoid = ""
    if known_angles:
        avoid = "\n\nThe channel already covered these ideas - do NOT repeat them:\n" + "\n".join(
            f"- {a}" for a in known_angles[-80:])
    niche = f"\nChannel niche: {ex.niche}." if ex.niche else ""
    user = (
        f"Episode: {episode_title}{niche}\n"
        f"Write {count + 2} scripts in {ex.language}, ordered from strongest to weakest."
        f"{avoid}\n\n<transcript>\n{_transcript_text(t)}\n</transcript>"
    )
    plan = claude.parse(SYSTEM, user, ScriptPlan, label="scénáře")
    return plan.scripts


# ---------------------------------------------------------------- kontrola originality

def _norm_tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def longest_copied_run(script_text: str, transcript_text: str, n_max: int = 30) -> int:
    """Délka nejdelšího úseku slov (n-gramu), který je ve scénáři i v přepisu."""
    src = _norm_tokens(transcript_text)
    dst = _norm_tokens(script_text)
    best = 0
    for n in range(4, n_max + 1):
        grams = {tuple(src[i:i + n]) for i in range(len(src) - n + 1)}
        if any(tuple(dst[i:i + n]) in grams for i in range(len(dst) - n + 1)):
            best = n
        else:
            break
    return best


def filter_scripts(scripts: list[Script], t: Transcript, cfg: ClientConfig) -> list[Script]:
    """Kvalita + originalita: zahodí slabé a opsané scénáře, vrátí nejlepší N."""
    full = " ".join(w.w for w in t.words)
    keep: list[Script] = []
    for sc in sorted(scripts, key=lambda s: -s.score):
        text = " ".join(line.text for line in sc.lines)
        run = longest_copied_run(text, full)
        words = len(text.split())
        if run >= 10:
            log.warning("Scénář „%s“ zahozen: %d slov doslova z přepisu", sc.title, run)
            continue
        if run >= 8:
            log.warning("Scénář „%s“: %d slov doslova z přepisu (hraniční)", sc.title, run)
        if sc.score < cfg.explainer.min_score:
            log.info("Scénář „%s“ zahozen: skóre %d < %d", sc.title, sc.score, cfg.explainer.min_score)
            continue
        if not 60 <= words <= 200:
            log.info("Scénář „%s“ zahozen: %d slov", sc.title, words)
            continue
        keep.append(sc)
        if len(keep) >= cfg.explainer.shorts_per_episode:
            break
    return keep
