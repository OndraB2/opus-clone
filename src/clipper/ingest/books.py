"""Zdroj: knihy, které jsou volným dílem (Project Gutenberg). Každý den další část do fronty.

Části nepotřebují přepis – text se rovnou uloží jako transcript.json a video začíná ve stavu
TRANSCRIBED, takže pipeline pokračuje psaním scénářů.
"""

from __future__ import annotations

import json
import logging
import re

import httpx

from clipper.config import BookSource, ClientConfig, get_settings
from clipper.db import Video, VideoStatus, kv_get, kv_set, select, session, utcnow
from clipper.download import video_dir
from clipper.ingest import add_video
from clipper.transcribe import Segment, Transcript, Word

log = logging.getLogger(__name__)

TXT_URL = "https://www.gutenberg.org/cache/epub/{id}/pg{id}.txt"
UA = {"User-Agent": "clipper/0.1 (public-domain book excerpts)"}


def strip_gutenberg(raw: str) -> tuple[str, dict]:
    """Vrátí (čistý text, metadata z hlavičky). Odstraní hlavičku a licenční patičku Gutenbergu."""
    meta = {}
    for key in ("Title", "Author", "Translator"):
        m = re.search(rf"^{key}:\s*(.+)$", raw[:5000], re.M)
        if m:
            meta[key.lower()] = m.group(1).strip()
    start = re.search(r"^\*\*\* ?START OF (THE|THIS) PROJECT GUTENBERG EBOOK.*$", raw, re.M | re.I)
    end = re.search(r"^\*\*\* ?END OF (THE|THIS) PROJECT GUTENBERG EBOOK.*$", raw, re.M | re.I)
    body = raw[start.end() if start else 0: end.start() if end else len(raw)]
    body = body.replace("\r\n", "\n")
    body = re.sub(r"^\s*(Produced by|E-text prepared by|Transcribed by).*?\n\n", "", body, flags=re.S | re.I)
    return body.strip(), meta


def split_parts(text: str, words_per_part: int) -> list[str]:
    """Rozdělí text po odstavcích na části o zhruba `words_per_part` slovech."""
    paras = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    paras = [p for p in paras if len(p.split()) >= 4]  # bez nadpisů a čísel kapitol samotných
    parts, cur, n = [], [], 0
    for p in paras:
        cur.append(p)
        n += len(p.split())
        if n >= words_per_part:
            parts.append("\n\n".join(cur))
            cur, n = [], 0
    if cur and (n >= words_per_part * 0.3 or not parts):
        parts.append("\n\n".join(cur))
    elif cur:
        parts[-1] += "\n\n" + "\n\n".join(cur)  # krátký zbytek připojit k poslední části
    return parts


def load_book(book: BookSource) -> tuple[str, str, str]:
    """(čistý text, název, autor) – stažený soubor se cachuje do data/books/."""
    cache = get_settings().data_dir / "books" / f"{book.gutenberg_id}.txt"
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        r = httpx.get(TXT_URL.format(id=book.gutenberg_id), headers=UA, timeout=60, follow_redirects=True)
        r.raise_for_status()
        cache.write_text(r.text, encoding="utf-8")
    body, meta = strip_gutenberg(cache.read_text(encoding="utf-8"))
    title = book.title or meta.get("title", f"Book {book.gutenberg_id}")
    author = book.author or meta.get("author", "")
    return body, title, author


def to_transcript(part: str) -> Transcript:
    """Text části → Transcript (segmenty = odstavce; „časy“ jsou jen pořadí, nic se nepřehrává)."""
    paras = part.split("\n\n")
    segments = [Segment(text=p, s=float(i), e=float(i) + 1) for i, p in enumerate(paras)]
    words, t = [], 0.0
    for p in paras:
        for w in p.split():
            words.append(Word(w=w, s=t, e=t + 0.3))
            t += 0.3
    return Transcript(language="en", words=words, segments=segments)


def _added_today(client: str) -> int:
    start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    with session() as s:
        return len(list(s.exec(select(Video.id).where(
            Video.client == client, Video.id.startswith("book:"), Video.created_at >= start))))


def poll(cfg: ClientConfig) -> int:
    """Přidá další části knih do fronty (v rámci denního limitu). Vrací počet přidaných."""
    bc = cfg.sources.books
    if not bc.enabled or not bc.items:
        return 0
    remaining = bc.parts_per_day - _added_today(cfg.name)
    added = 0
    for book in bc.items:
        if remaining <= 0:
            break
        key = f"book_progress:{cfg.name}:{book.gutenberg_id}"
        nxt = max(int(kv_get(key, "0") or 0), book.skip_parts)
        try:
            body, title, author = load_book(book)
        except httpx.HTTPError as e:
            log.warning("Kniha %s se nestáhla: %s", book.gutenberg_id, e)
            continue
        parts = split_parts(body, bc.words_per_part)
        while nxt < len(parts) and remaining > 0:
            vid = f"book:{book.gutenberg_id}:{nxt:03d}"
            name = f"{title} by {author}" if author else title
            v, new = add_video(cfg.name, f"https://www.gutenberg.org/ebooks/{book.gutenberg_id}", name,
                               status=VideoStatus.TRANSCRIBED, vid=vid)
            if new:
                d = video_dir(vid)
                (d / "transcript.json").write_text(json.dumps(to_transcript(parts[nxt]).model_dump()))
                log.info("Kniha: %s, část %d/%d do fronty", name, nxt + 1, len(parts))
                remaining -= 1
                added += 1
            nxt += 1
            kv_set(key, str(nxt))
    if remaining > 0 and added == 0 and all(
            int(kv_get(f"book_progress:{cfg.name}:{b.gutenberg_id}", "0") or 0) > 0 for b in bc.items):
        log.warning("%s: všechny knihy jsou zpracované – přidej do sources.books.items další", cfg.name)
    return added
