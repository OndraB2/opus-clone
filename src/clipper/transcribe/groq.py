"""Přepis přes Groq Whisper API (OpenAI-kompatibilní endpoint, word timestamps)."""

from __future__ import annotations

import logging
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

from clipper import costs
from clipper.config import get_settings
from clipper.download import probe
from clipper.transcribe import Segment, Transcript, Word, monotonic

log = logging.getLogger(__name__)

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
CHUNK = 600.0  # délka části v sekundách
OVERLAP = 5.0  # překryv, aby se neusekla slova na hranici


def _request(path: Path, key: str, model: str) -> dict:
    for attempt in range(5):
        with path.open("rb") as f:
            r = httpx.post(
                URL,
                headers={"Authorization": f"Bearer {key}"},
                files={"file": (path.name, f, "audio/mpeg")},
                data={
                    "model": model,
                    "response_format": "verbose_json",
                    "timestamp_granularities[]": ["word", "segment"],
                    "temperature": "0",
                },
                timeout=300,
            )
        if r.status_code == 429 or r.status_code >= 500:
            wait = float(r.headers.get("retry-after", 2 ** attempt * 5))
            log.warning("Groq %s, čekám %.0fs", r.status_code, wait)
            time.sleep(wait)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Groq: opakovaně selhal požadavek")


def transcribe_groq(audio: Path) -> Transcript:
    s = get_settings()
    if not s.groq_api_key:
        raise RuntimeError("Chybí GROQ_API_KEY (nebo nastav TRANSCRIBER=local)")
    total = probe(audio)["duration"]
    words: list[Word] = []
    segments: list[Segment] = []
    language = ""
    with tempfile.TemporaryDirectory() as tmp:
        start = 0.0
        while start < total:
            part = Path(tmp) / f"part_{int(start)}.mp3"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-ss", str(start), "-t", str(CHUNK + OVERLAP),
                 "-i", str(audio), "-c", "copy", str(part)],
                check=True,
            )
            log.info("Groq přepis %.0f–%.0f s / %.0f s", start, start + CHUNK, total)
            data = _request(part, s.groq_api_key, s.groq_model)
            secs = min(CHUNK + OVERLAP, total - start)
            costs.record("groq", costs.groq_cost(s.groq_model, secs), round(secs, 1), "s", note=s.groq_model)
            language = language or data.get("language", "")
            # Z každé části bereme jen slova začínající v jejím "vlastním" okně.
            lo, hi = start, start + CHUNK
            for w in data.get("words") or []:
                ws = float(w["start"]) + start
                if lo <= ws < hi:
                    words.append(Word(w=w["word"].strip(), s=ws, e=float(w["end"]) + start))
            for sg in data.get("segments") or []:
                ss = float(sg["start"]) + start
                if lo <= ss < hi:
                    segments.append(Segment(text=sg["text"].strip(), s=ss, e=float(sg["end"]) + start))
            start += CHUNK
    return Transcript(language=language, words=monotonic([w for w in words if w.w]), segments=segments)
