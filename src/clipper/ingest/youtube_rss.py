"""Sledování YouTube kanálů přes veřejný RSS feed (bez API klíče)."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET

import httpx

from clipper.config import ClientConfig
from clipper.db import VideoStatus, kv_get, kv_set
from clipper.ingest import add_video

log = logging.getLogger(__name__)

FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}


def fetch_feed(channel_id: str) -> list[tuple[str, str]]:
    r = httpx.get(FEED.format(channel_id), timeout=30, follow_redirects=True)
    r.raise_for_status()
    root = ET.fromstring(r.text)
    out = []
    for e in root.findall("a:entry", NS):
        vid = e.findtext("yt:videoId", namespaces=NS)
        title = e.findtext("a:title", default="", namespaces=NS)
        if vid:
            out.append((vid, title))
    return out


def poll(cfg: ClientConfig) -> int:
    """Přidá nová videa ze všech kanálů klienta. Vrací počet nových."""
    new = 0
    for ch in cfg.sources.youtube_channels:
        try:
            entries = fetch_feed(ch)
        except Exception as e:  # noqa: BLE001 – výpadek jednoho kanálu nesmí zastavit ostatní
            log.warning("RSS %s selhal: %s", ch, e)
            continue
        first_run = kv_get(f"rss_init:{ch}") is None
        for vid, title in entries:
            # Při prvním načtení bez backfillu jen označíme stávající videa jako viděná.
            status = VideoStatus.SKIPPED if first_run and not cfg.sources.backfill else VideoStatus.DISCOVERED
            _, added = add_video(cfg.name, f"https://www.youtube.com/watch?v={vid}", title, status)
            if added and status == VideoStatus.DISCOVERED:
                log.info("Nové video %s: %s", vid, title)
                new += 1
        kv_set(f"rss_init:{ch}", "1")
    return new
