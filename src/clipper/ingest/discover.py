"""Automatické hledání zdrojů: top/trendující podcasty v nice → nové epizody → Claude vybere nejlepší.

Audio se bere přímo z RSS podcastu (MP3), takže se vůbec nesahá na YouTube.
Poskytovatelé žebříčků:
- apple_charts: žebříčky Apple Podcasts podle kategorie (bez klíče)
- podcastindex: trending z Podcast Index API (zdarma, klíč z podcastindex.org)
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx
from pydantic import BaseModel, Field

from clipper import claude
from clipper.config import ClientConfig, DiscoverConfig, get_settings
from clipper.db import Video, kv_get, kv_set, select, session, utcnow
from clipper.ingest import add_video

log = logging.getLogger(__name__)

UA = {"User-Agent": "clipper/0.1 (podcast idea discovery)"}
ITUNES_NS = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}

# Kategorie Apple Podcasts → genre ID (lze zadat i přímo číslem)
APPLE_GENRES = {
    "business": 1321, "entrepreneurship": 1493, "investing": 1412, "management": 1491,
    "marketing": 1492, "careers": 1410, "technology": 1318, "science": 1533, "education": 1304,
    "health & fitness": 1512, "society & culture": 1324, "news": 1489, "history": 1487,
    "sports": 1545, "comedy": 1303, "true crime": 1488,
}


@dataclass
class Podcast:
    name: str
    feed_url: str
    rank: int  # pořadí v žebříčku (1 = nejlepší)


@dataclass
class Episode:
    podcast: str
    title: str
    description: str
    url: str  # přímý odkaz na audio
    guid: str
    published: datetime
    duration: int | None
    rank: int
    page: str = ""  # veřejná stránka epizody (do popisku místo odkazu na MP3)

    @property
    def video_id(self) -> str:
        return "pod:" + hashlib.sha1((self.guid or self.url).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- žebříčky

def _apple_feed_url(itunes_id: str) -> str | None:
    key = f"itunes_feed:{itunes_id}"
    cached = kv_get(key)
    if cached is not None:
        return cached or None
    r = httpx.get("https://itunes.apple.com/lookup", params={"id": itunes_id, "entity": "podcast"},
                  headers=UA, timeout=20)
    r.raise_for_status()
    res = r.json().get("results") or [{}]
    url = res[0].get("feedUrl") or ""
    kv_set(key, url)
    return url or None


def apple_charts(dc: DiscoverConfig) -> list[Podcast]:
    out: dict[str, Podcast] = {}
    for cat in dc.categories:
        genre = cat if str(cat).isdigit() else APPLE_GENRES.get(str(cat).lower())
        if not genre:
            log.warning("Neznámá kategorie Apple Podcasts '%s' (použij název z APPLE_GENRES nebo genre ID)", cat)
            continue
        url = f"https://itunes.apple.com/{dc.country}/rss/toppodcasts/limit={dc.top_n}/genre={genre}/json"
        r = httpx.get(url, headers=UA, timeout=30)
        r.raise_for_status()
        entries = r.json().get("feed", {}).get("entry", [])
        ids = [(e["id"]["attributes"]["im:id"], e["im:name"]["label"], i + 1) for i, e in enumerate(entries)]
        with ThreadPoolExecutor(8) as pool:
            feeds = list(pool.map(lambda x: _safe(_apple_feed_url, x[0]), ids))
        for (pid, name, rank), feed in zip(ids, feeds):
            if feed and (pid not in out or out[pid].rank > rank):
                out[pid] = Podcast(name, feed, rank)
    return list(out.values())


def podcastindex_trending(dc: DiscoverConfig) -> list[Podcast]:
    s = get_settings()
    if not (s.podcastindex_key and s.podcastindex_secret):
        raise RuntimeError("Chybí PODCASTINDEX_KEY / PODCASTINDEX_SECRET (registrace zdarma na podcastindex.org)")
    now = str(int(time.time()))
    auth = hashlib.sha1((s.podcastindex_key + s.podcastindex_secret + now).encode()).hexdigest()
    r = httpx.get(
        "https://api.podcastindex.org/api/1.0/podcasts/trending",
        params={"max": dc.top_n * max(1, len(dc.categories)), "lang": "en", "cat": ",".join(dc.categories)},
        headers={**UA, "X-Auth-Date": now, "X-Auth-Key": s.podcastindex_key, "Authorization": auth},
        timeout=30,
    )
    r.raise_for_status()
    return [Podcast(f["title"], f["url"], i + 1) for i, f in enumerate(r.json().get("feeds", [])) if f.get("url")]


# ---------------------------------------------------------------- epizody z RSS

def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 – jeden rozbitý feed nesmí shodit hledání
        log.debug("%s%s selhalo: %s", fn.__name__, args, e)
        return None


def parse_duration(text: str | None) -> int | None:
    if not text:
        return None
    text = text.strip()
    try:
        if ":" in text:
            secs = 0
            for part in text.split(":"):
                secs = secs * 60 + int(float(part))
            return secs
        return int(float(text))
    except ValueError:
        return None


def parse_feed(xml: bytes, podcast: Podcast, since: datetime) -> list[Episode]:
    root = ET.fromstring(xml)
    channel = root.find("channel")
    if channel is None:
        return []
    out = []
    for it in channel.findall("item"):
        enc = it.find("enclosure")
        if enc is None or not (enc.get("type", "").startswith("audio") or enc.get("url", "").split("?")[0].endswith(
                (".mp3", ".m4a", ".aac"))):
            continue
        try:
            published = parsedate_to_datetime(it.findtext("pubDate") or "")
        except (TypeError, ValueError):
            continue
        if published.tzinfo is None:
            published = published.replace(tzinfo=UTC)
        if published < since:
            continue
        out.append(Episode(
            podcast=podcast.name,
            title=(it.findtext("title") or "").strip(),
            description=(it.findtext("itunes:summary", namespaces=ITUNES_NS) or it.findtext("description") or "")
            .strip()[:600],
            url=enc.get("url"),
            guid=(it.findtext("guid") or "").strip(),
            published=published,
            duration=parse_duration(it.findtext("itunes:duration", namespaces=ITUNES_NS)),
            rank=podcast.rank,
            page=(it.findtext("link") or "").strip(),
        ))
    return out


def _fetch_episodes(podcast: Podcast, since: datetime) -> list[Episode]:
    r = httpx.get(podcast.feed_url, headers=UA, timeout=30, follow_redirects=True)
    r.raise_for_status()
    return parse_feed(r.content, podcast, since)


# ---------------------------------------------------------------- výběr přes Claude

class EpisodePick(BaseModel):
    index: int = Field(description="Index of the episode in the list")
    score: int = Field(description="1-100: how likely the episode yields ideas that a broad audience "
                                   "(people who never heard of the guest) would stop scrolling for")
    reason: str = Field(description="One short sentence")


class EpisodeRanking(BaseModel):
    picks: list[EpisodePick]


RANK_SYSTEM = """You pick source episodes for a faceless short-form channel that turns podcast \
IDEAS into original narrated explainers. Judge only from the podcast name, episode title and \
description.

The most important criterion is BROAD APPEAL: a stranger scrolling Shorts, who has never heard of \
the podcast or the guest, must care about the topic within one second.

Prefer:
- Famous companies, products or people (Apple, Tesla, SpaceX, OpenAI, Costco, Nvidia, Buffett, Musk) \
or a big question everyone has an opinion on (AI and jobs, getting rich, why prices rise, why giants fail).
- Topics touching everyday life: money, careers, work, technology people use, big-brand stories.
- Guests who share concrete stories, numbers and counter-intuitive lessons about those topics.

Avoid:
- Narrow trade or B2B topics: a single industry's operations (construction contractors, mortgage \
processing, insurance, logistics software, government bids), enterprise tools, niche fintech.
- Episodes centred on a small company or a person the audience does not know, unless the lesson \
is clearly universal from the title alone.
- News recaps, Q&A/call-in shows, trailers, reruns/"best of" compilations, ads, politics, banter, \
and anything off-niche.

Score honestly: a solid but narrow industry interview is 40-55, not 70."""


def rank_episodes(episodes: list[Episode], cfg: ClientConfig, count: int) -> list[tuple[Episode, EpisodePick]]:
    listing = "\n".join(
        f"[{i}] {e.podcast} | {e.title} | {(e.description or '').replace(chr(10), ' ')[:300]}"
        for i, e in enumerate(episodes))
    niche = cfg.explainer.niche or ", ".join(cfg.sources.discover.categories)
    user = (f"Channel niche: {niche}\nPick the {count} best episodes (or fewer if the rest are weak), "
            f"best first.\n\n{listing}")
    ranking = claude.parse(RANK_SYSTEM, user, EpisodeRanking, label="výběr epizod", max_tokens=8000)
    out = []
    for p in ranking.picks:
        if 0 <= p.index < len(episodes):
            out.append((episodes[p.index], p))
    return out


# ---------------------------------------------------------------- hlavní funkce

def _added_today(client: str) -> int:
    start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    with session() as s:
        return len(list(s.exec(select(Video.id).where(
            Video.client == client, Video.id.startswith("pod:"), Video.created_at >= start))))


def candidates(cfg: ClientConfig) -> list[Episode]:
    dc = cfg.sources.discover
    podcasts = podcastindex_trending(dc) if dc.provider == "podcastindex" else apple_charts(dc)
    block = [b.lower() for b in dc.blocklist]
    podcasts = [p for p in podcasts if not any(b in p.name.lower() for b in block)]
    since = datetime.now(UTC) - timedelta(days=dc.max_age_days)
    with ThreadPoolExecutor(8) as pool:
        lists = list(pool.map(lambda p: _safe(_fetch_episodes, p, since) or [], podcasts))
    eps = [e for lst in lists for e in lst]
    min_dur = cfg.sources.min_source_duration
    eps = [e for e in eps if e.duration is None or e.duration >= min_dur]
    with session() as s:
        known = set(s.exec(select(Video.id).where(Video.id.in_([e.video_id for e in eps])))) if eps else set()
    eps = [e for e in eps if e.video_id not in known]
    eps.sort(key=lambda e: (e.rank, -e.published.timestamp()))
    log.info("Objevování %s: %d podcastů, %d nových epizod", cfg.name, len(podcasts), len(eps))
    return eps[:dc.max_candidates]


def discover(cfg: ClientConfig, dry_run: bool = False) -> list[tuple[Episode, EpisodePick]]:
    from clipper import costs

    with costs.context(cfg.name, "discover"):
        return _discover(cfg, dry_run)


def _discover(cfg: ClientConfig, dry_run: bool = False) -> list[tuple[Episode, EpisodePick]]:
    """Najde nové epizody, nechá Claude vybrat nejlepší a přidá je do fronty (v rámci denního rozpočtu)."""
    dc = cfg.sources.discover
    remaining = dc.episodes_per_day - _added_today(cfg.name)
    if remaining <= 0 and not dry_run:
        log.info("Objevování %s: denní limit %d epizod vyčerpán", cfg.name, dc.episodes_per_day)
        return []
    eps = candidates(cfg)
    if not eps:
        return []
    picks = [(e, p) for e, p in rank_episodes(eps, cfg, max(remaining, 1) + 2) if p.score >= dc.min_score]
    picks = picks[:max(remaining, 0) if not dry_run else len(picks)]
    if not dry_run:
        for e, p in picks:
            add_video(cfg.name, e.url, f"{e.podcast} — {e.title}", vid=e.video_id, page_url=e.page)
            log.info("Přidána epizoda (%d) %s — %s: %s", p.score, e.podcast, e.title, p.reason)
        kv_set(f"discover_last:{cfg.name}", json.dumps({"at": utcnow().isoformat(), "added": len(picks)}))
    return picks
