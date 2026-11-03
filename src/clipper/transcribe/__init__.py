"""Přepis audia na slova s časovými značkami (word-level)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from pydantic import BaseModel

from clipper.config import get_settings

log = logging.getLogger(__name__)


class Word(BaseModel):
    w: str
    s: float
    e: float


def monotonic(words: list[Word], gap: float = 0.01) -> list[Word]:
    """Srovná časy slov: Whisper (hlavně přes Groq) občas vrátí začátek slova dřív, než začalo
    předchozí. Pořadí slov zůstává, jen se posunou začátky tak, aby rostly."""
    out: list[Word] = []
    for w in words:
        s = w.s if not out else max(w.s, out[-1].s + gap)
        out.append(Word(w=w.w, s=s, e=max(w.e, s + 0.05)))
    return out


class Segment(BaseModel):
    text: str
    s: float
    e: float


class Transcript(BaseModel):
    language: str = ""
    words: list[Word]
    segments: list[Segment]

    def words_between(self, start: float, end: float) -> list[Word]:
        return [w for w in self.words if w.e > start and w.s < end]

    def text_between(self, start: float, end: float) -> str:
        return " ".join(w.w for w in self.words_between(start, end))


def transcribe(audio: Path, out_dir: Path) -> Transcript:
    """Přepíše audio (výsledek cachuje do transcript.json, podruhé se neplatí)."""
    cache = out_dir / "transcript.json"
    if cache.exists():
        return Transcript.model_validate_json(cache.read_text())
    s = get_settings()
    if s.transcriber == "groq":
        from clipper.transcribe.groq import transcribe_groq
        t = transcribe_groq(audio)
    else:
        from clipper.transcribe.local import transcribe_local
        t = transcribe_local(audio)
    if not t.words:
        raise RuntimeError("Přepis neobsahuje žádná slova (video bez řeči?)")
    cache.write_text(json.dumps(t.model_dump(), ensure_ascii=False))
    return t
