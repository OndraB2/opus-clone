"""Výběr klipů přes Claude: hook, uzavřená myšlenka, metadata v jazyce videa."""

from __future__ import annotations

import logging

import anthropic
from pydantic import BaseModel, Field

from clipper.config import ClientConfig, get_settings
from clipper.transcribe import Transcript

log = logging.getLogger(__name__)


# $ za milion tokenů (vstup, výstup) – jen pro odhad ceny v logu
PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}


class ClipIdea(BaseModel):
    start: float = Field(description="Začátek klipu v sekundách původního videa")
    end: float = Field(description="Konec klipu v sekundách původního videa")
    hook_text: str = Field(description="První věta klipu (hook)")
    title: str = Field(description="Krátký úderný titulek pro Shorts/Reels/TikTok, max 90 znaků")
    description: str = Field(description="Popisek příspěvku, 1–3 věty")
    hashtags: list[str] = Field(description="3–6 hashtagů bez mezer, včetně #")
    score: int = Field(description="Odhad virálního potenciálu 1–100")
    reason: str = Field(description="Proč klip funguje samostatně (krátce)")


class ClipPlan(BaseModel):
    clips: list[ClipIdea]


SYSTEM = """You are an expert short-form video editor who turns long videos (podcasts, \
interviews, talks, streams) into standalone vertical clips for TikTok, Instagram Reels and \
YouTube Shorts.

A good clip:
- opens with a strong hook in the first 1-3 seconds (a bold claim, surprising fact, question, \
conflict or emotional moment) - never with filler, greetings or mid-sentence context;
- makes sense to a viewer who has not seen the rest of the video;
- ends on a closed thought (punchline, conclusion, answer) - never mid-sentence;
- is dense: no long pauses, tangents or setup that only pays off later.

Timing rules: use the timestamps in the transcript (seconds from the start of the video). \
Start exactly where the hook sentence begins and end where the closing sentence ends. \
Clips must not overlap.

Write title, description, hashtags and hook_text in the same language as the transcript \
(if the transcript mixes languages, use the dominant one). Titles should create curiosity \
without being misleading clickbait."""


def _format_transcript(t: Transcript) -> str:
    return "\n".join(f"[{sg.s:.1f}-{sg.e:.1f}] {sg.text}" for sg in t.segments)


def select_with_claude(t: Transcript, client_cfg: ClientConfig, video_title: str,
                       peaks: list[tuple[float, float]], count: int) -> list[ClipIdea]:
    s = get_settings()
    hints = ""
    if peaks:
        lst = ", ".join(f"{p:.0f}s (intensity {v:.2f})" for p, v in peaks)
        hints = (f"\n\nYouTube audience retention data: viewers rewatched these moments the most: "
                 f"{lst}. Treat them as strong signals, but only pick a moment if the transcript "
                 f"around it forms a good standalone clip.")
    extra = f"\n\nExtra instructions from the client: {client_cfg.instructions}" if client_cfg.instructions else ""
    user = (
        f"Video title: {video_title}\n"
        f"Find the {count} best clips, each between {client_cfg.min_duration:.0f} and "
        f"{client_cfg.max_duration:.0f} seconds long, ordered from best to worst."
        f"{hints}{extra}\n\n<transcript>\n{_format_transcript(t)}\n</transcript>"
    )

    client = anthropic.Anthropic(max_retries=4)
    try:
        resp = client.messages.parse(
            model=s.claude_model,
            max_tokens=16000,
            system=SYSTEM,
            messages=[{"role": "user", "content": user}],
            output_format=ClipPlan,
            output_config={"effort": s.claude_effort},
            # Při odmítnutí bezpečnostním filtrem API samo zkusí doporučený záložní model.
            extra_headers={"anthropic-beta": "server-side-fallback-2026-07-01"},
            extra_body={"fallbacks": "default"},
        )
    except anthropic.BadRequestError as e:
        raise RuntimeError(f"Claude odmítl požadavek (400): {e.message}") from e
    except anthropic.AuthenticationError as e:
        raise RuntimeError("Neplatný nebo chybějící ANTHROPIC_API_KEY") from e

    if resp.stop_reason == "refusal":
        cat = resp.stop_details.category if resp.stop_details else None
        raise RuntimeError(f"Claude odmítl vybrat klipy (kategorie: {cat})")
    if resp.stop_reason == "max_tokens" or resp.parsed_output is None:
        raise RuntimeError(f"Claude nevrátil platný výsledek (stop_reason={resp.stop_reason})")
    u = resp.usage
    price_in, price_out = PRICES.get(resp.model, (0.0, 0.0))
    cost = (u.input_tokens * price_in + u.output_tokens * price_out) / 1e6
    log.info("Claude navrhl %d klipů | model %s | vstup %d tok, výstup %d tok | ≈ %.3f $ (request %s)",
             len(resp.parsed_output.clips), resp.model, u.input_tokens, u.output_tokens, cost, resp._request_id)
    return resp.parsed_output.clips
