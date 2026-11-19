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
from clipper.explainer.longform import LONG_CRAFT, LongScript, render_long

log = logging.getLogger(__name__)

API = "https://en.wikipedia.org/w/api.php"
PAGEVIEWS = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/"
             "{title}/daily/{start}/{end}")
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
with concrete numbers and turning points. Prefer stories many people already know or are curious \
about (well-known brands, people in the news) over obscure ones. Return exact article titles as they \
appear on Wikipedia."""

DOC_SYSTEM = """You are the head writer of a faceless YouTube channel. You turn ONE English \
Wikipedia article into a gripping documentary-style narration (8-10 minutes, 1200-1500 words).

Rules:
- Use only facts that are in the article; never invent numbers, quotes, dates or events. If the \
article is vague, stay vague.
- Write in your own words (do not copy sentences); tell it as a story with tension, stakes and \
turning points, not as an encyclopedia entry.
- Curiosity loop: the intro poses the story's central mystery or paradox. In the first chapters, \
offer the obvious explanation, then overturn it (roughly a quarter of the way in) to reveal the real, \
deeper story - make that reversal unmistakable, or viewers think they already know the answer and leave.
- 4-6 chapters in chronological or dramatic order; each chapter has one clear takeaway.
- Short spoken sentences. Each sentence gets 3 literal stock-footage search terms for what that sentence \
shows (1-3 words, no brand or person names, last one a safe generic fallback - see the `broll` field).
- Real photos: when a photo list is provided, set `photo` on sentences the photo truly shows (a person, \
place, product or event being discussed) - roughly every second or third sentence while relevant, each \
photo at most twice, never a mismatched one.
- Add a `lower_third` (name + role/year) the first time each key person or company appears - at most 6.
- Mark 0-2 emphasis words per sentence. Add an animated `graphic` to at most one sentence per chapter: \
a timeline of key dates, a counter for a striking number or a comparison - only with values from the article.
- Outro: the single biggest lesson from the story.""" + LONG_CRAFT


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


def pageviews(title: str, days: int = 60) -> list[int]:
    """Denní počty zobrazení článku (lidé, ne boti) za posledních `days` dní, nejstarší první."""
    from datetime import timedelta
    from urllib.parse import quote

    end = utcnow().date() - timedelta(days=1)  # dnešek ještě není spočítaný
    start = end - timedelta(days=days - 1)
    url = PAGEVIEWS.format(title=quote(title.replace(" ", "_"), safe=""), start=start.strftime("%Y%m%d"),
                           end=end.strftime("%Y%m%d"))
    r = httpx.get(url, headers=_headers(), timeout=30)
    if r.status_code == 404:  # článek bez dat
        return []
    r.raise_for_status()
    return [int(i.get("views", 0)) for i in r.json().get("items", [])]


def interest(views: list[int]) -> tuple[float, float]:
    """(průměr zobrazení za den, trend = posledních 14 dní ÷ předchozí období)."""
    if not views:
        return 0.0, 1.0
    avg = sum(views) / len(views)
    recent, before = views[-14:], views[:-14]
    if not before or not sum(before):
        return avg, 1.0
    return avg, (sum(recent) / len(recent)) / (sum(before) / len(before))


def _canonical(titles: list[str]) -> dict[str, str | None]:
    """Návrh → skutečný název článku (přesměrování, velká písmena); None = neexistuje / rozcestník."""
    data = _get({"action": "query", "titles": "|".join(titles[:50]), "redirects": 1, "prop": "pageprops"})
    q = data.get("query", {})
    hops = {x["from"]: x["to"] for x in q.get("normalized", []) + q.get("redirects", [])}
    ok = {p["title"] for p in q.get("pages", [])
          if not p.get("missing") and "disambiguation" not in (p.get("pageprops") or {})}
    out = {}
    for t in titles:
        final = t
        for _ in range(3):  # normalizace → přesměrování
            final = hops.get(final, final)
        out[t] = final if final in ok else None
    return out


def rank_topics(titles: list[str], done: set[str], min_daily: int = 0) -> list[str]:
    """Návrhy seřazené podle zájmu: čtenost × bonus za rostoucí trend × mírný bonus za pořadí od Claude.

    Méně čtené než min_daily jdou až na konec (použijí se, jen když nic jiného neprojde).
    """
    canon = _canonical(titles)
    scored = []
    for rank, t in enumerate(titles):
        final = canon.get(t)
        if not final or final.lower() in done or final in [s[0] for s in scored]:
            continue
        try:
            avg, trend = interest(pageviews(final))
        except httpx.HTTPError as e:
            log.warning("Čtenost '%s' nezjištěna: %s", final, e)
            avg, trend = 0.0, 1.0
        boost = min(3.0, max(1.0, trend)) ** 0.5  # 3× vyšší čtenost než obvykle → ×1,7
        claude_bonus = 1 + 0.3 * (len(titles) - rank) / len(titles)
        scored.append((final, avg, trend, avg * boost * claude_bonus))
    scored.sort(key=lambda s: (s[1] < min_daily, -s[3]))
    for final, avg, trend, score in scored:
        log.info("Téma %-40s %7.0f čtení/den, trend ×%.1f, skóre %.0f", final, avg, trend, score)
    return [s[0] for s in scored]


def choose_article(cfg: ClientConfig) -> Article | None:
    """Další téma: nejdřív vlastní fronta (wiki.topics), jinak návrhy od Claude seřazené podle čtenosti
    na Wikipedii a ověřené (existuje, není rozcestník, je dost dlouhý, ještě nebyl)."""
    wc = cfg.explainer.wiki
    done = {t.lower() for t in _done(cfg)}
    candidates = [t for t in wc.topics if t.lower() not in done]
    if not candidates:
        niche = cfg.explainer.niche or "business, startups, money, tech"
        user = (f"Channel niche: {niche}\nSuggest 12 article titles. Already covered (do not repeat):\n"
                + "\n".join(f"- {t}" for t in sorted(done)[-150:]))
        candidates = claude.parse(TOPIC_SYSTEM, user, TopicIdeas, label="témata Wikipedie",
                                  max_tokens=4000).titles
        if wc.rank_by_views:
            try:
                candidates = rank_topics(candidates, done, wc.min_daily_views) or candidates
            except httpx.HTTPError as e:  # bez řazení se pokračuje v pořadí od Claude
                log.warning("Řazení témat podle čtenosti selhalo: %s", e)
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
