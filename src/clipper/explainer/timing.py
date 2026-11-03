"""Časování namluveného scénáře: slova z Whisperu → začátek/konec každé věty scénáře."""

from __future__ import annotations

import difflib
import re
from pathlib import Path

from clipper.config import get_settings
from clipper.transcribe import Word


def _tok(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def narration_words(audio: Path) -> list[Word]:
    """Slova s časy z vygenerovaného hlasu (Groq, případně lokální Whisper)."""
    if get_settings().groq_api_key:
        from clipper.transcribe.groq import transcribe_groq
        return transcribe_groq(audio).words
    from clipper.transcribe.local import transcribe_local
    return transcribe_local(audio).words


def align_lines(lines: list[str], words: list[Word], total: float) -> list[tuple[float, float]]:
    """Vrátí souvislé intervaly [(start, end)] pro každou větu scénáře.

    Slova scénáře se spárují se slovy z Whisperu (difflib), začátek věty = čas jejího
    prvního spárovaného slova. Nespárované věty se dopočítají interpolací.
    """
    script_toks: list[tuple[int, str]] = [
        (li, _tok(w)) for li, line in enumerate(lines) for w in line.split() if _tok(w)]
    heard = [_tok(w.w) for w in words]
    sm = difflib.SequenceMatcher(a=[t for _, t in script_toks], b=heard, autojunk=False)
    first_time: dict[int, float] = {}
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            li = script_toks[a + k][0]
            first_time.setdefault(li, words[b + k].s)
            first_time[li] = min(first_time[li], words[b + k].s)

    n = len(lines)
    starts: list[float | None] = [first_time.get(i) for i in range(n)]
    starts[0] = 0.0
    # Doplnit chybějící interpolací podle počtu slov
    lengths = [max(1, len(line.split())) for line in lines]
    for i in range(1, n):
        if starts[i] is None:
            j = next((k for k in range(i + 1, n) if starts[k] is not None), None)
            prev_t = starts[i - 1]
            next_t = starts[j] if j is not None else total
            span_words = sum(lengths[i - 1:(j if j is not None else n)])
            starts[i] = prev_t + (next_t - prev_t) * lengths[i - 1] / span_words
    # Monotónnost (Whisper občas přehodí pořadí)
    for i in range(1, n):
        starts[i] = max(starts[i], starts[i - 1] + 0.3)
    ends = [starts[i + 1] for i in range(n - 1)] + [total]
    return [(round(s, 3), round(e, 3)) for s, e in zip(starts, ends)]
