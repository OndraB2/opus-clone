"""Dlouhá videa (8–10 min, 16:9) z článků Wikipedie: příběhy firem, zakladatelů a byznysových zvratů.

Fakta se berou jen z článku, text je vlastními slovy. Popisek uvádí zdroj a licenci
(Wikipedia, CC BY-SA 4.0).
"""

from __future__ import annotations

import json
import logging
import re

import httpx
from pydantic import BaseModel, Field

from clipper import claude
from clipper.config import ClientConfig, get_settings
from clipper.db import Clip, Video, kv_get, kv_set, session, utcnow
from clipper.explainer.longform import LongScript, render_long

log = logging.getLogger(__name__)

API = "https://en.wikipedia.org/w/api.php"
DROP_SECTIONS = ("See also", "References", "External links", "Notes", "Further reading", "Bibliography",
                 "Citations", "Sources", "Footnotes")
MAX_CHARS = 60000  # ~15 tis. tokenů


class Article(BaseModel):
    title: str
    url: str
    text: str


class TopicIdeas(BaseModel):
    titles: list[str] = Field(description="Exact English Wikipedia article titles, best first")


TOPIC_SYSTEM = """You pick topics for a faceless YouTube channel that publishes 8-10 minute \
documentary-style videos based on English Wikipedia articles. Great topics have a dramatic arc: \
a company or founder that nearly failed, a bold bet, a famous rivalry, a collapse or a comeback, \
with concrete numbers and turning points. Return exact article titles as they appear on Wikipedia."""

DOC_SYSTEM = """You are the head writer of a faceless YouTube channel. You turn ONE English \
Wikipedia article into a gripping documentary-style narration (8-10 minutes, 1200-1500 words).

Rules:
- Use only facts that are in the article; never invent numbers, quotes, dates or events. If the \
article is vague, stay vague.
- Write in your own words (do not copy sentences); tell it as a story with tension, stakes and \
turning points, not as an encyclopedia entry.
- Intro: a strong hook in the first sentence (the most dramatic moment or paradox) and a clear \
promise of what the viewer will learn.
- 4-6 chapters in chronological or dramatic order, smooth transitions, one clear lesson at the end \
of each chapter.
- Short spoken sentences. Each sentence gets 2-3 concrete, filmable stock-footage search terms.
- Real photos: when a photo list is provided, set `photo` on sentences the photo truly shows (a person, \
place, product or event being discussed) - roughly every second or third sentence while relevant, each \
photo at most twice, never a mismatched one.
- Add a `lower_third` (name + role/year) the first time each key person or company appears - at most 6.
- Mark 0-2 emphasis words per sentence. Add an animated `graphic` to at most one sentence per chapter: \
a timeline of key dates, a counter for a striking number or a comparison - only with values from the article.
- Outro: the single biggest lesson from the story and a subscribe call-to-action."""


def _headers() -> dict:
    """User-Agent podle pravidel Wikimedie: název nástroje + kontakt na provozovatele."""
    contact = get_settings().wikimedia_contact
    if not contact:
        raise RuntimeError("Wikipedia vyžaduje kontakt v User-Agent: nastav v .env WIKIMEDIA_CONTACT "
                           "(tvůj e-mail nebo web), viz https://w.wiki/4wJS")
    import unicodedata

    # HTTP hlavičky smí obsahovat jen ASCII: „Ondřej Bíll“ → „Ondrej Bill“
    contact = unicodedata.normalize("NFKD", contact).encode("ascii", "ignore").decode().strip()
    return {"User-Agent": f"DistilledIdeasBot/0.1 ({contact}) clipper/0.1"}


def _get(params: dict) -> dict:
    r = httpx.get(API, params={"format": "json", "formatversion": 2, **params}, headers=_headers(), timeout=30)
    r.raise_for_status()
    return r.json()


def _clean(text: str) -> str:
    # uříznout sekce s odkazy/literaturou (== See also == …)
    pattern = r"\n==+\s*(" + "|".join(map(re.escape, DROP_SECTIONS)) + r")\s*==+.*"
    text = re.split(pattern, text, maxsplit=1, flags=re.S)[0]
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_CHARS]


def fetch_article(title: str) -> Article | None:
    """Prostý text článku (TextExtracts). None, když neexistuje nebo je rozcestník."""
    data = _get({"action": "query", "prop": "extracts|info|pageprops", "explaintext": 1, "inprop": "url",
                 "redirects": 1, "titles": title})
    pages = data.get("query", {}).get("pages", [])
    if not pages or pages[0].get("missing") or "disambiguation" in (pages[0].get("pageprops") or {}):
        return None
    p = pages[0]
    return Article(title=p["title"], url=p.get("fullurl", ""), text=_clean(p.get("extract", "")))


def _done(cfg: ClientConfig) -> list[str]:
    return json.loads(kv_get(f"wiki_done:{cfg.name}", "[]") or "[]")


def choose_article(cfg: ClientConfig) -> Article | None:
    """Další téma: nejdřív vlastní fronta (wiki.topics), jinak návrhy od Claude ověřené proti Wikipedii."""
    wc = cfg.explainer.wiki
    done = {t.lower() for t in _done(cfg)}
    candidates = [t for t in wc.topics if t.lower() not in done]
    if not candidates:
        niche = cfg.explainer.niche or "business, startups, money, tech"
        user = (f"Channel niche: {niche}\nSuggest 12 article titles. Already covered (do not repeat):\n"
                + "\n".join(f"- {t}" for t in sorted(done)[-150:]))
        candidates = claude.parse(TOPIC_SYSTEM, user, TopicIdeas, label="témata Wikipedie",
                                  max_tokens=4000).titles
    for title in candidates:
        try:
            art = fetch_article(title)
        except httpx.HTTPStatusError as e:
            log.warning("Wikipedia '%s': HTTP %s – %s", title, e.response.status_code, e.response.text[:200])
            if e.response.status_code == 403:  # porušení pravidel → nezkoušet dál
                return None
            continue
        except httpx.HTTPError as e:
            log.warning("Wikipedia '%s': %s", title, e)
            continue
        if art and art.title.lower() not in done and len(art.text) >= wc.min_article_chars:
            return art
        log.info("Wikipedia: '%s' přeskočeno (neexistuje / krátké / už bylo)", title)
    return None


def build_wiki_longform(cfg: ClientConfig, topic: str | None = None, force: bool = False) -> Clip | None:
    from clipper import costs

    with costs.context(cfg.name, "build_wiki_longform"):
        return _build_wiki_longform(cfg, topic, force)


def _build_wiki_longform(cfg: ClientConfig, topic: str | None = None, force: bool = False) -> Clip | None:
    today = utcnow().date().isoformat()
    if not force and kv_get(f"wiki_last:{cfg.name}") == today:
        log.info("Wiki long-form %s: dnes už hotovo", cfg.name)
        return None
    art = fetch_article(topic) if topic else choose_article(cfg)
    if not art:
        log.warning("Wiki long-form %s: žádné vhodné téma", cfg.name)
        return None
    log.info("Wiki long-form %s: %s (%d znaků)", cfg.name, art.title, len(art.text))
    from clipper.explainer.commons import article_photos, prompt_list
    try:
        photos = article_photos(art.title)
    except httpx.HTTPError as e:
        log.warning("Fotky z Commons pro '%s' nenačteny: %s", art.title, e)
        photos = []
    log.info("Wiki long-form %s: %d volných fotek z Commons", cfg.name, len(photos))
    photo_block = (f"\n\nReal photos you can show (Wikimedia Commons):\n{prompt_list(photos)}" if photos else "")
    user = (f"Write the video in {cfg.explainer.language}. Article: {art.title}{photo_block}\n\n"
            f"<article>\n{art.text}\n</article>")
    script = claude.parse(DOC_SYSTEM, user, LongScript, label="wiki scénář")
    slug = re.sub(r"[^a-z0-9]+", "-", art.title.lower()).strip("-")[:60]
    vid = f"wiki:{cfg.name}:{slug}"
    sources = f"Source:\n• Wikipedia – {art.title}: {art.url} (CC BY-SA 4.0)"
    clip = render_long(cfg, vid, script, sources, score=80, photos=photos)
    with session() as s:
        v = s.get(Video, vid)
        v.page_url = art.url
        s.add(v)
        s.commit()
    kv_set(f"wiki_done:{cfg.name}", json.dumps(_done(cfg) + [art.title]))
    kv_set(f"wiki_last:{cfg.name}", today)
    return clip
