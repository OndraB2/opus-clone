"""Kontrola záběrů: Claude podle náhledů vybere ke každé větě kandidáty, kteří k ní opravdu sedí.

Jeden požadavek na video (dlouhá videa po dávkách), levný model (verify_model). Náhledy se
stáhnou a zmenší (base64), aby šlo o pár set tokenů na obrázek. Při chybě se nic nekontroluje
a záběry se vyberou postaru.
"""

from __future__ import annotations

import base64
import io
import logging

import httpx
from PIL import Image
from pydantic import BaseModel, Field

from clipper import claude
from clipper.explainer.broll import Stock

log = logging.getLogger(__name__)

THUMB_W = 320  # px – stačí k posouzení, ~100 tokenů na obrázek
MAX_IMAGES = 80  # obrázků na jeden požadavek (API jich unese víc, ale dávky drží požadavky malé)

SYSTEM = """You check stock footage for a narrated video. For each numbered sentence you get candidate \
clips (one preview frame each). Rank the candidates that visually fit what the sentence says or \
evokes - a viewer should not find the shot random or off-topic. Leave out candidates that do not fit \
(wrong subject, unrelated scene, misleading, low quality, visible text/logos that contradict the \
sentence). Prefer a literal match of what the sentence talks about; a plain but clearly related shot \
beats a striking one that is off-topic. An empty ranking is fine when nothing fits."""


class Pick(BaseModel):
    sentence: int
    ranking: list[str] = Field(description="Candidate labels (e.g. '3b') that fit, best first; [] if none")


class Picks(BaseModel):
    picks: list[Pick]


def _thumb_b64(url: str) -> str | None:
    try:
        r = httpx.get(url, timeout=20, follow_redirects=True)
        r.raise_for_status()
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
    except (httpx.HTTPError, OSError) as e:
        log.debug("Náhled %s nestažen: %s", url, e)
        return None
    img.thumbnail((THUMB_W, THUMB_W))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return base64.standard_b64encode(buf.getvalue()).decode()


def _batch(items: list[tuple[int, str, list[Stock]]], model: str) -> dict[int, list[Stock]]:
    content: list[dict] = []
    labels: dict[str, tuple[int, Stock]] = {}
    for idx, sentence, cands in items:
        content.append({"type": "text", "text": f"\nSentence {idx}: {sentence}"})
        for j, c in enumerate(cands):
            data = _thumb_b64(c.thumb)
            if not data:
                continue
            label = f"{idx}{chr(97 + j)}"
            labels[label] = (idx, c)
            content.append({"type": "text", "text": f"Candidate {label}:"})
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                         "data": data}})
    if not labels:
        return {}
    content.append({"type": "text", "text": "Return a ranking for every sentence above."})
    picks = claude.parse(SYSTEM, content, Picks, label="kontrola záběrů", max_tokens=8000,
                         model=model, effort="low")
    out: dict[int, list[Stock]] = {}
    for p in picks.picks:
        out[p.sentence] = [labels[lb][1] for lb in p.ranking if lb in labels and labels[lb][0] == p.sentence]
    return out


def choose(sentences: list[tuple[int, str, list[Stock]]], model: str) -> dict[int, list[Stock]]:
    """sentences: [(index věty, text, kandidáti)] → {index: vhodní kandidáti od nejlepšího}."""
    out: dict[int, list[Stock]] = {}
    batch: list[tuple[int, str, list[Stock]]] = []
    count = 0
    for item in sentences:
        if batch and count + len(item[2]) > MAX_IMAGES:
            out.update(_batch(batch, model))
            batch, count = [], 0
        batch.append(item)
        count += len(item[2])
    if batch:
        out.update(_batch(batch, model))
    rejected = sum(1 for i, _, c in sentences if c and not out.get(i))
    log.info("Kontrola záběrů: %d vět, u %d nesedí žádný kandidát", len(sentences), rejected)
    return out
