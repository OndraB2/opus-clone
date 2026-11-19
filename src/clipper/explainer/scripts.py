"""Claude: z přepisu epizody vybere nápady a napíše k nim původní scénáře shortů."""

from __future__ import annotations

import logging
import re

from typing import Literal

from pydantic import BaseModel, Field

from clipper import claude
from clipper.config import ClientConfig
from clipper.experiments import ending_instructions, hook_instructions, rotation
from clipper.transcribe import Transcript

log = logging.getLogger(__name__)

# Rozsah slov scénáře podle konce (experiment ending). Delší scénář by se při renderu zrychloval
# (hlas až o 20 %), aby se vešel do limitu shortu – prompt říká max 135, smyčka 55–80.
WORDS = {"loop": (45, 95), "": (60, 140), "cta": (60, 140)}


class GraphicItem(BaseModel):
    label: str = Field(description="Short label, max 28 characters (e.g. 'Bending Spoons', 'Founded')")
    value: float = Field(description="The number (for a timeline: the year, e.g. 2003)")


class Graphic(BaseModel):
    """Animovaná infografika přes záběr během věty (šablona vykreslí kód, Claude dodá data)."""

    kind: Literal["counter", "compare", "timeline"] = Field(description=(
        "counter = one big number counting up (1 item); compare = two values side by side (2 items); "
        "timeline = 2-4 dated events in order (items with year as value)"))
    title: str = Field(default="", description="Optional caption, max 5 words")
    prefix: str = Field(default="", description="Unit before the number, e.g. '$'")
    suffix: str = Field(default="", description="Unit after the number, e.g. '%', 'B', 'M', ' years'")
    items: list[GraphicItem]


class LowerThird(BaseModel):
    name: str = Field(description="Person, company or place name, max 30 characters")
    detail: str = Field(default="", description="Role and/or year, max 40 characters, e.g. 'Founder & CEO, 2003'")


class Line(BaseModel):
    text: str = Field(description="One spoken sentence of the narration")
    broll: list[str] = Field(description=(
        "3 stock-footage search terms in English, 1-3 words each, for what the viewer should SEE while this "
        "exact sentence is spoken. Literal and filmable (objects, places, people doing things), as found in "
        "Pexels/Pixabay. Stock libraries have no brands or real people: describe the look instead "
        "(Costco -> 'warehouse store aisle', a CEO -> 'businessman on stage', Bitcoin -> 'crypto coins'). "
        "Most specific first; the last one a safe generic shot that still fits (e.g. 'counting money')."))
    emphasis: list[str] = Field(default_factory=list, description=(
        "0-2 words copied exactly from this sentence to highlight on screen: the number, name or key "
        "concept carrying its meaning. Never filler words."))
    graphic: Graphic | None = Field(default=None, description=(
        "Optional animated infographic shown while this sentence is spoken. Only for a real number, "
        "comparison or sequence of dates stated in the source - never invent or estimate values."))
    photo: str = Field(default="", description=(
        "Long-form documentaries only: ID of a real photo from the provided list (e.g. 'P3') that shows "
        "what this sentence is about; empty when none fits"))
    lower_third: LowerThird | None = Field(default=None, description=(
        "Long-form only: on-screen name caption when a key person, company or place is first introduced"))


class Script(BaseModel):
    angle: str = Field(description="The core idea in one short sentence (used for deduplication)")
    title: str = Field(description="Curiosity-driven video title, max 70 characters, naming the concrete "
                                   "subject (person, company, number, thing); no clickbait lies, no vague teasers")
    lines: list[Line] = Field(description="Narration sentences in order; the first sentence is the hook")
    description: str = Field(description="Post description, 1-3 sentences")
    hashtags: list[str] = Field(description="3-6 hashtags including #")
    source_ts: float = Field(description="Second in the episode where the idea is discussed")
    score: int = Field(description="Honest estimate of how compelling the short is, 1-100")
    hook_style: str = Field(default="", description="The hook style assigned to this script, if any")
    ending: str = Field(default="", description="The ending format assigned to this script, if any")


class ScriptPlan(BaseModel):
    scripts: list[Script]


PODCAST_INTRO = """You are a head writer for a faceless short-form video channel (YouTube Shorts, \
TikTok, Instagram Reels). You read podcast transcripts and turn the best IDEAS into ORIGINAL \
narrated scripts. You never retell the episode and never copy its wording.

Originality rules (hard requirements):
- Write everything in your own words. Never reuse more than 6 consecutive words from the transcript.
- Do not impersonate or quote the guest at length; you may attribute an idea briefly \
("one founder argues…", or by name if helpful), but the script is your own explanation.
- Add value: context, a concrete example, a number, a counter-intuitive takeaway or a practical lesson.
- Facts must be accurate; if the transcript contains a claim you cannot verify, frame it as the \
speaker's opinion.

Broad appeal (the glance test):
- Pick ideas that matter to someone who has never heard of the guest or their company. The hook and \
title must be about a universal question, a famous company/person or an everyday problem - never \
about an unknown company, founder or niche industry process.
- A small company or guest may appear as the example that proves the point, but not as the subject \
(not "How Figure cut loan costs with blockchain" but "Why getting a mortgage still takes 45 days").
- Skip ideas that only people inside one trade would care about, even if they are interesting. \
Score such scripts below 60.
"""

BOOK_INTRO = """You are a head writer for a faceless short-form video channel (YouTube Shorts, \
TikTok, Instagram Reels). You read passages from classic public-domain books and turn their most \
powerful IDEAS into ORIGINAL narrated scripts for a modern audience.

Rules:
- The book is in the public domain, so you may quote ONE short, memorable line per script verbatim \
(max ~25 words), clearly attributed ("Marcus Aurelius wrote: …"). Everything else is your own words.
- Explain what the idea means and how to apply it in modern life (work, money, relationships, \
anxiety, social media) with one concrete, relatable example.
- Stay faithful to the author's meaning; do not invent quotes or historical facts.
- Avoid clichés and generic motivation; each script needs one specific, surprising insight.
"""

SCRIPT_CRAFT = """
Script craft:
- 100-130 words total (~40-52 seconds spoken). Never exceed 135 words.
- Sentence 1 is the hook: a bold, specific, curiosity-creating statement or question, max ~12 words, \
understandable instantly with zero context (viewers decide to swipe within 1-2 seconds). No greetings, \
no "In this video", no setup before it.
- Title: it is also shown on screen during the first ~3 seconds, so it is part of the hook. Make it \
concrete - a specific thing, number, image or everyday problem ("America Ran Its Lights on Old Soviet \
Nukes", "Why Big Fires Eat Logs That Kill Small Ones", "Why Reading Minds Is Making You Miserable"). \
Never vague teaser formulas that hide the subject ("The Hidden Reason...", "...Isn't What You'd Guess", \
"The Truth About...", "The Secret...").
- Title variety: every title needs a different structure and opening words. Never start most titles \
with the same name (e.g. "Marcus Aurelius' ...", "Tesla ..."); at most one title per batch may open with \
the author's or company's name - lead with the viewer's problem, a striking image or a question instead. \
Also avoid the opening words and patterns of the channel's recent titles if they are listed.
- Short, punchy spoken sentences; one idea per sentence; build tension, then pay it off.
- End with a satisfying conclusion or lesson (a call-to-action is added separately - do not write one).
- For every sentence give 3 stock-footage search terms that show what THAT sentence says (see the \
`broll` field): literal, filmable, 1-3 words, no brand or person names, never abstract words like \
"success" or "growth".
- Add a `graphic` to at most 2 sentences per script (never the first one), only where a concrete \
number, comparison or timeline from the source makes the point land. Values must come from the source.
- For every sentence mark 0-2 emphasis words (copied exactly from the sentence): the number, name or \
key concept that carries its meaning - they are highlighted on screen. Never filler words.
- Each script must stand alone and cover a different idea."""

SYSTEM = PODCAST_INTRO + SCRIPT_CRAFT  # zpětná kompatibilita


def system_prompt(kind: str) -> str:
    return (BOOK_INTRO if kind == "book" else PODCAST_INTRO) + SCRIPT_CRAFT


def _transcript_text(t: Transcript) -> str:
    return "\n".join(f"[{sg.s:.0f}] {sg.text}" for sg in t.segments)


def write_scripts(t: Transcript, cfg: ClientConfig, episode_title: str,
                  known_angles: list[str], kind: str = "podcast",
                  recent_titles: list[str] | None = None) -> list[Script]:
    """kind: "podcast" (přepis s časy) | "book" (úryvek z knihy, která je volným dílem).

    recent_titles: poslední názvy kanálu – Claude je nemá napodobovat (šablonovité názvy = slabší dosah).
    """
    ex = cfg.explainer
    count = ex.shorts_per_episode
    avoid = ""
    if known_angles:
        avoid = "\n\nThe channel already covered these ideas - do NOT repeat them:\n" + "\n".join(
            f"- {a}" for a in known_angles[-80:])
    if recent_titles:
        avoid += ("\n\nRecent titles on the channel - do NOT reuse their opening words or structure:\n"
                  + "\n".join(f"- {t}" for t in recent_titles[-20:]))
    niche = f"\nChannel niche: {ex.niche}." if ex.niche else ""
    extra = f"\nChannel instructions: {cfg.instructions}" if cfg.instructions else ""
    hooks = rotation(ex.experiments.hook, count + 2)  # experiment: náhodně přidělené typy háčku
    if hooks:
        extra += hook_instructions(hooks)
    endings = rotation(ex.experiments.ending, count + 2)  # experiment: smyčka vs. výzva k odběru
    if endings:
        extra += ending_instructions(endings)
    if kind == "book":
        label, body = "Book", "\n\n".join(sg.text for sg in t.segments)
        tag = "excerpt"
    else:
        label, body, tag = "Episode", _transcript_text(t), "transcript"
    user = (
        f"{label}: {episode_title}{niche}{extra}\n"
        f"Write {count + 2} scripts in {ex.language}, ordered from strongest to weakest."
        f"{avoid}\n\n<{tag}>\n{body}\n</{tag}>"
    )
    plan = claude.parse(system_prompt(kind), user, ScriptPlan, label="scénáře")
    # přidělení platí podle pořadí, ne podle toho, co Claude vyplnil (bez experimentu si pole
    # vymýšlí, např. ending="lesson", a ve vyhodnocení by vznikla falešná varianta)
    for i, sc in enumerate(plan.scripts):
        sc.hook_style = hooks[i] if i < len(hooks) else ""
        sc.ending = endings[i] if i < len(endings) else ""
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
        limit = cfg.explainer.max_copied_words
        if run > limit:
            log.warning("Scénář „%s“ zahozen: %d slov doslova z přepisu", sc.title, run)
            continue
        if run >= limit - 1:
            log.warning("Scénář „%s“: %d slov doslova z přepisu (hraniční)", sc.title, run)
        if sc.score < cfg.explainer.min_score:
            log.info("Scénář „%s“ zahozen: skóre %d < %d", sc.title, sc.score, cfg.explainer.min_score)
            continue
        lo, hi = WORDS.get(sc.ending, WORDS[""])
        if not lo <= words <= hi:
            log.info("Scénář „%s“ zahozen: %d slov (povoleno %d–%d)", sc.title, words, lo, hi)
            continue
        keep.append(sc)
        if len(keep) >= cfg.explainer.shorts_per_episode:
            break
    return keep
