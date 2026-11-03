"""Záběry na pozadí: Pexels (podle klíčových slov z věty) nebo gameplay z vlastní složky."""

from __future__ import annotations

import hashlib
import json
import logging
import random
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from clipper.config import ExplainerConfig, get_settings
from clipper.download import VIDEO_EXTS, probe

log = logging.getLogger(__name__)

PEXELS_SEARCH = "https://api.pexels.com/v1/videos/search"


@dataclass
class Shot:
    path: Path | None  # None = neutrální barevné pozadí (nouzově)
    offset: float  # odkud ve zdroji začít
    duration: float
    loop: bool = False  # zdroj je kratší → opakovat
    credit: str = ""  # autor na Pexels (do popisku)


@dataclass
class BrollPicker:
    cfg: ExplainerConfig
    orientation: str  # "portrait" | "landscape"
    seed: int = 0
    used: set[int] = field(default_factory=set)
    credits: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.cache = get_settings().data_dir / "broll"
        (self.cache / "search").mkdir(parents=True, exist_ok=True)
        gp = self.cfg.gameplay_dir
        self.gameplay = sorted(p for p in gp.glob("*") if p.suffix.lower() in VIDEO_EXTS) if gp.exists() else []

    # ------------------------------------------------------------ veřejné API

    def shot(self, keywords: list[str], duration: float) -> Shot:
        mode = self.cfg.background
        has_pexels = bool(get_settings().pexels_api_key)
        want_gameplay = mode == "gameplay" or (mode == "mix" and self.rng.random() < self.cfg.gameplay_ratio)
        if not want_gameplay and has_pexels:
            for kw in keywords:
                s = self._pexels(kw, duration)
                if s:
                    return s
        if self.gameplay:
            return self._gameplay(duration)
        if has_pexels and want_gameplay:  # gameplay chtěný, ale složka prázdná → Pexels
            for kw in keywords:
                s = self._pexels(kw, duration)
                if s:
                    return s
        log.warning("Žádný záběr pro %s (chybí PEXELS_API_KEY i gameplay) → barevné pozadí", keywords)
        return Shot(None, 0.0, duration)

    # ------------------------------------------------------------ gameplay

    def _gameplay(self, duration: float) -> Shot:
        src = self.rng.choice(self.gameplay)
        length = probe(src)["duration"]
        if length <= duration + 1:
            return Shot(src, 0.0, duration, loop=True)
        return Shot(src, self.rng.uniform(0, length - duration - 0.5), duration)

    # ------------------------------------------------------------ Pexels

    def _search(self, query: str) -> list[dict]:
        key = hashlib.sha1(f"{query}|{self.orientation}".encode()).hexdigest()[:16]
        cache = self.cache / "search" / f"{key}.json"
        if cache.exists():
            return json.loads(cache.read_text())
        r = httpx.get(PEXELS_SEARCH, headers={"Authorization": get_settings().pexels_api_key},
                      params={"query": query, "orientation": self.orientation, "size": "medium",
                              "per_page": 20}, timeout=30)
        if r.status_code == 429:
            log.warning("Pexels: překročen limit požadavků")
            return []
        r.raise_for_status()
        videos = r.json().get("videos", [])
        cache.write_text(json.dumps(videos))
        return videos

    def _best_file(self, video: dict) -> dict | None:
        """Soubor s rozlišením nejblíž cílovým 1080 px na kratší straně (mp4)."""
        files = [f for f in video.get("video_files", []) if f.get("file_type") == "video/mp4"
                 and f.get("width") and f.get("height")]
        good = [f for f in files if min(f["width"], f["height"]) >= 1080]
        pool = good or files
        if not pool:
            return None
        return min(pool, key=lambda f: abs(min(f["width"], f["height"]) - 1080))

    def _pexels(self, query: str, duration: float) -> Shot | None:
        try:
            videos = self._search(query)
        except httpx.HTTPError as e:
            log.warning("Pexels hledání '%s' selhalo: %s", query, e)
            return None
        portrait = self.orientation == "portrait"
        candidates = [v for v in videos if v["id"] not in self.used
                      and (v["height"] > v["width"]) == portrait and v.get("duration", 0) >= 3]
        if not candidates:
            return None
        # Přednost mají dost dlouhé záběry; mírná náhodnost proti opakování stejných videí
        long_enough = [v for v in candidates if v["duration"] >= duration + 0.5]
        v = self.rng.choice((long_enough or candidates)[:6])
        f = self._best_file(v)
        if not f:
            return None
        path = self.cache / f"pexels_{v['id']}_{f['id']}.mp4"
        if not path.exists():
            with httpx.stream("GET", f["link"], follow_redirects=True, timeout=120) as r:
                r.raise_for_status()
                with path.open("wb") as fh:
                    for chunk in r.iter_bytes():
                        fh.write(chunk)
        self.used.add(v["id"])
        name = (v.get("user") or {}).get("name", "")
        if name and name not in self.credits:
            self.credits.append(name)
        loop = v["duration"] < duration + 0.5
        offset = 0.0 if loop else self.rng.uniform(0, max(0.0, v["duration"] - duration - 0.5))
        return Shot(path, offset, duration, loop=loop, credit=name)
