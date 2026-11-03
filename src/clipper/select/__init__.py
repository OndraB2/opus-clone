"""Výběr klipů: Claude nad přepisem (+ heatmapa jako nápověda), záložně heuristika."""

from __future__ import annotations

import logging
import os

from clipper.config import ClientConfig
from clipper.select.heatmap import find_peaks, window
from clipper.select.llm import ClipIdea
from clipper.select.snap import overlap, snap
from clipper.transcribe import Transcript

log = logging.getLogger(__name__)


def _heuristic(t: Transcript, cfg: ClientConfig, duration: float,
               peaks: list[tuple[float, float]], count: int) -> list[ClipIdea]:
    """Bez LLM: okna kolem vrcholů heatmapy, jinak rovnoměrně rozložená okna."""
    if peaks:
        wins = [window(p, duration) for p, _ in peaks]
        scores = [int(v * 100) for _, v in peaks]
    else:
        part = duration / count
        wins = [(i * part + part / 2 - cfg.max_duration / 2, i * part + part / 2 + cfg.max_duration / 2)
                for i in range(count)]
        scores = [50] * count
    ideas = []
    for (s, e), sc in zip(wins, scores):
        text = t.text_between(max(0.0, s), e)
        first = text.split(". ")[0][:90]
        ideas.append(ClipIdea(start=max(0.0, s), end=e, hook_text=first, title=first,
                              description=text[:200], hashtags=[], score=sc, reason="heuristic"))
    return ideas


def select_clips(t: Transcript, cfg: ClientConfig, title: str, duration: float,
                 heatmap: list[dict] | None, selector: str = "auto") -> list[ClipIdea]:
    count = cfg.clips_per_video
    peaks = find_peaks(heatmap, n=count + 2, min_gap=cfg.max_duration)
    if peaks:
        log.info("Heatmapa: %d vrcholů %s", len(peaks), [round(p) for p, _ in peaks])
    else:
        log.info("Heatmapa není k dispozici, výběr jen podle přepisu")

    use_llm = selector == "llm" or (selector == "auto" and os.environ.get("ANTHROPIC_API_KEY"))
    if use_llm:
        from clipper.select.llm import select_with_claude
        ideas = select_with_claude(t, cfg, title, peaks, count + 2)
    else:
        log.warning("Bez ANTHROPIC_API_KEY: používám heuristický výběr")
        ideas = _heuristic(t, cfg, duration, peaks, count)

    chosen: list[ClipIdea] = []
    for idea in sorted(ideas, key=lambda i: -i.score):
        s, e = snap(t.words, idea.start, idea.end, cfg.min_duration, cfg.max_duration)
        if e - s < cfg.min_duration * 0.6:
            continue
        if any(overlap((s, e), (c.start, c.end)) > 0.3 for c in chosen):
            continue
        chosen.append(idea.model_copy(update={"start": s, "end": e}))
        if len(chosen) >= count:
            break
    return chosen
