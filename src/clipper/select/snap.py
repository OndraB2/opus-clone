"""Zarovnání střihů na hranice vět/slov podle word-level přepisu."""

from __future__ import annotations

from clipper.transcribe import Word

END_PUNCT = (".", "?", "!", "…", "。", "？", "！")
PAUSE = 0.7  # pauza v řeči, kterou bereme jako hranici myšlenky


def _sentence_starts(words: list[Word]) -> list[int]:
    return [i for i in range(len(words))
            if i == 0 or words[i - 1].w.endswith(END_PUNCT) or words[i].s - words[i - 1].e > PAUSE]


def _sentence_ends(words: list[Word]) -> list[int]:
    n = len(words)
    return [i for i in range(n)
            if i == n - 1 or words[i].w.endswith(END_PUNCT) or words[i + 1].s - words[i].e > PAUSE]


def _nearest(values: list[float], t: float, tol: float) -> float | None:
    best = min(values, key=lambda v: abs(v - t), default=None)
    return best if best is not None and abs(best - t) <= tol else None


def snap(words: list[Word], start: float, end: float, min_dur: float, max_dur: float,
         tol: float = 4.0) -> tuple[float, float]:
    """Posune start na začátek věty a konec na konec věty, dodrží min/max délku."""
    if not words:
        return start, end
    starts = [words[i].s for i in _sentence_starts(words)]
    ends = [words[i].e for i in _sentence_ends(words)]
    all_s = [w.s for w in words]
    all_e = [w.e for w in words]

    s = _nearest(starts, start, tol) or _nearest(all_s, start, 1e9)
    e = _nearest([x for x in ends if x > s], end, tol) or _nearest([x for x in all_e if x > s], end, 1e9)
    if e is None:
        e = s + min_dur

    if e - s > max_dur:  # příliš dlouhé → poslední konec věty, který se vejde
        fit = [x for x in ends if s + min_dur <= x <= s + max_dur]
        fit = fit or [x for x in all_e if s < x <= s + max_dur]
        e = max(fit) if fit else s + max_dur
    if e - s < min_dur:  # příliš krátké → první konec věty po minimu
        ext = [x for x in ends if s + min_dur <= x <= s + max_dur]
        ext = ext or [x for x in all_e if s + min_dur <= x <= s + max_dur]
        e = min(ext) if ext else min(s + min_dur, all_e[-1])

    # Malé okraje, ale ne do sousedních slov.
    prev_end = max((w.e for w in words if w.e <= s), default=0.0)
    next_start = min((w.s for w in words if w.s >= e), default=e + 1.0)
    s = max(prev_end, s - 0.15, 0.0)
    e = min(next_start - 0.05, e + 0.35) if next_start > e else e
    return round(s, 3), round(e, 3)


def overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Podíl překryvu vůči kratšímu z intervalů (0–1)."""
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    shorter = min(a[1] - a[0], b[1] - b[0]) or 1.0
    return inter / shorter
