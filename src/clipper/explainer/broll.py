"""Záběry na pozadí: stock (Pexels / Pixabay podle klíčových slov z věty) nebo gameplay z vlastní složky."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from clipper.config import ExplainerConfig, get_settings
from clipper.db import kv_get, kv_set
from clipper.download import VIDEO_EXTS, probe

log = logging.getLogger(__name__)

PEXELS_SEARCH = "https://api.pexels.com/v1/videos/search"
PIXABAY_SEARCH = "https://pixabay.com/api/videos/"
STOCK_MEMORY_KEY = "stock_used"


@dataclass
class Stock:
    """Kandidátní záběr ze stock knihovny."""

    uid: str
    duration: float
    width: int
    height: int
    url: str
    user: str
    source: str  # "Pexels" | "Pixabay"
    thumb: str = ""  # náhledový obrázek (pro kontrolu záběrů)


@dataclass
class Shot:
    path: Path | None  # None = neutrální barevné pozadí (nouzově)
    offset: float  # odkud ve zdroji začít
    duration: float
    loop: bool = False  # zdroj je kratší → opakovat
    credit: str = ""  # autor záběru (do popisku)
    pending: bool = False  # gameplay, jehož přesné místo se doplní až po naplánování (finalize)
    still: bool = False  # fotka (Wikimedia Commons) – statický obrázek, pohyb dodá compose


class GameplayTrack:
    """Jeden souvislý úsek gameplaye pro celé video.

    Úsek se vybere tak, aby se nepřekrýval s pasážemi použitými v dřívějších videích
    (paměť v DB), a záběry z něj se berou postupně – obraz nikdy neskáče.
    """

    MAX_MEMORY = 300  # kolik použitých úseků na soubor si pamatovat

    def __init__(self, files: list[Path], need: float, rng: random.Random,
                 fixed: dict | None = None) -> None:
        """fixed = {"file": název, "start": s} → použít uložený úsek (přerenderování), nic nerezervovat."""
        self.rng = rng
        pinned = next((f for f in files if fixed and f.name == fixed.get("file")), None)
        if pinned:
            self.path, self.length = pinned, probe(pinned)["duration"]
            self.loop = self.length <= need + 1
            self.cursor = 0.0 if self.loop else min(float(fixed["start"]), max(0.0, self.length - need - 0.5))
            log.info("Gameplay: %s od %.0f s (uložený úsek, %.0f s)", self.path.name, self.cursor, need)
        else:
            lengths = {f: probe(f)["duration"] for f in files}
            # Přednost má soubor s nejvíc nepoužitého času (náhodně mezi rovnocennými)
            free = {f: lengths[f] - sum(e - s for s, e in self._used(f)) for f in files}
            best = max(free.values())
            self.path = rng.choice([f for f in files if free[f] >= best * 0.8])
            self.length = lengths[self.path]
            self.loop = self.length <= need + 1
            self.cursor = 0.0 if self.loop else self._choose_start(need)
            if not self.loop:
                self._remember(self.cursor, self.cursor + need)
            log.info("Gameplay: %s od %.0f s (%.0f s)", self.path.name, self.cursor, need)
        self.start = self.cursor
        # Kredit autora (licence CC BY apod.): první řádek souboru <název>.txt vedle videa
        side = self.path.with_suffix(".txt")
        self.credit = side.read_text(encoding="utf-8").strip().splitlines()[0] if side.exists() else ""

    def _key(self, f: Path) -> str:
        return f"gameplay_used:{f.name}"

    def _used(self, f: Path) -> list[list[float]]:
        return json.loads(kv_get(self._key(f), "[]") or "[]")

    def _choose_start(self, need: float) -> float:
        used = self._used(self.path)
        if sum(e - s for s, e in used) > 0.85 * self.length:
            log.info("Gameplay %s je skoro celý použitý → paměť se nuluje", self.path.name)
            used = []
            kv_set(self._key(self.path), "[]")
        cands = [self.rng.uniform(0, self.length - need - 0.5) for _ in range(60)]

        def overlap(c: float) -> float:
            return sum(max(0.0, min(c + need, e) - max(c, s)) for s, e in used)
        return min(cands, key=overlap)  # první kandidát bez překryvu, jinak nejmenší překryv

    def _remember(self, s: float, e: float) -> None:
        used = self._used(self.path) + [[round(s, 2), round(e, 2)]]
        kv_set(self._key(self.path), json.dumps(used[-self.MAX_MEMORY:]))

    def take(self, duration: float) -> Shot:
        """Další kus gameplaye navazující na předchozí."""
        offset = self.cursor % self.length if self.loop else self.cursor
        self.cursor += duration
        return Shot(self.path, offset, duration, loop=self.loop)


@dataclass
class BrollPicker:
    cfg: ExplainerConfig
    orientation: str  # "portrait" | "landscape"
    seed: int = 0
    total: float = 60.0  # délka celého videa
    gameplay_hint: dict | None = None  # uložený úsek gameplaye z dřívějšího renderu
    used: set[str] = field(default_factory=set)
    credits: list[str] = field(default_factory=list)  # autoři stock záběrů
    gameplay_credits: list[str] = field(default_factory=list)  # povinné kredity gameplaye (celý řádek)

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.cache = get_settings().data_dir / "broll"
        (self.cache / "search").mkdir(parents=True, exist_ok=True)
        gp = self.cfg.gameplay_dir
        self.gameplay = sorted(p for p in gp.glob("*") if p.suffix.lower() in VIDEO_EXTS) if gp.exists() else []
        self._track: GameplayTrack | None = None
        # Paměť stock záběrů napříč videi: {uid: čas posledního použití}
        self._stock_mem: dict[str, float] = json.loads(kv_get(STOCK_MEMORY_KEY, "{}") or "{}")

    # ------------------------------------------------------------ veřejné API

    def gameplay_track(self, need: float | None = None) -> GameplayTrack | None:
        """Souvislý úsek gameplaye; `need` = kolik ho video opravdu spotřebuje."""
        if self._track is None and self.gameplay:
            self._track = GameplayTrack(self.gameplay, need or self.total, self.rng, fixed=self.gameplay_hint)
            if self._track.credit and self._track.credit not in self.gameplay_credits:
                self.gameplay_credits.append(self._track.credit)
        return self._track

    @property
    def gameplay_segment(self) -> dict | None:
        """Použitý úsek (uloží se ke klipu, aby přerenderování vzalo stejný)."""
        return {"file": self._track.path.name, "start": round(self._track.start, 2)} if self._track else None

    def finalize(self, shots: list[tuple[Shot, float, float]]) -> list[tuple[Shot, float, float]]:
        """Doplní gameplay záběry z jednoho úseku dlouhého přesně jako jejich součet (mix režim)."""
        need = sum(e - s for shot, s, e in shots if shot.pending)
        if not need:
            return shots
        track = self.gameplay_track(need)
        return [(track.take(e - s) if shot.pending else shot, s, e) for shot, s, e in shots]

    def shot(self, keywords: list[str], duration: float, allow_gameplay: bool = True,
             prefer: list[Stock] | None = None, avoid: set[str] | None = None) -> Shot:
        mode = self.cfg.background
        has_stock = bool(self._providers())
        want_gameplay = allow_gameplay and (
            mode == "gameplay" or (mode == "mix" and self.rng.random() < self.cfg.gameplay_ratio))
        if not want_gameplay and has_stock:
            s = self._stock(keywords, duration, prefer, avoid)
            if s:
                return s
        if mode in ("stock", "pexels") and has_stock:
            # jen záběry k tématu: gameplay ani jako záloha (převzaté záběry mohou omezit dosah kanálu)
            s = self._stock(keywords, duration)  # bez vyřazených kontrolou záběrů – lepší než nic
            if s:
                return s
        elif allow_gameplay and self.gameplay:
            return Shot(None, 0.0, duration, pending=True)  # přesné místo doplní finalize()
        if has_stock and want_gameplay:  # gameplay chtěný, ale složka prázdná → stock
            s = self._stock(keywords, duration)
            if s:
                return s
        log.warning("Žádný záběr pro %s (chybí klíč Pexels/Pixabay i gameplay) → barevné pozadí", keywords)
        return Shot(None, 0.0, duration)

    # ------------------------------------------------------------ stock záběry (Pexels, Pixabay)

    def _providers(self) -> list[str]:
        s = get_settings()
        return [name for name, key in (("pexels", s.pexels_api_key), ("pixabay", s.pixabay_api_key)) if key]

    def _cached_search(self, provider: str, query: str, fetch) -> list[Stock]:
        """Výsledky hledání se cachují (Pixabay to vyžaduje min. na 24 h)."""
        key = hashlib.sha1(f"{provider}|{query}|{self.orientation}".encode()).hexdigest()[:16]
        cache = self.cache / "search" / f"{key}.json"
        if cache.exists():
            return [Stock(**x) for x in json.loads(cache.read_text())]
        try:
            items = fetch(query)
        except httpx.HTTPError as e:
            log.warning("%s hledání '%s' selhalo: %s", provider, query, e)
            return []
        cache.write_text(json.dumps([x.__dict__ for x in items]))
        return items

    def _search_pexels(self, query: str) -> list[Stock]:
        r = httpx.get(PEXELS_SEARCH, headers={"Authorization": get_settings().pexels_api_key},
                      params={"query": query, "orientation": self.orientation, "size": "medium",
                              "per_page": 20}, timeout=30)
        if r.status_code == 429:
            log.warning("Pexels: překročen limit požadavků")
            return []
        r.raise_for_status()
        out = []
        for v in r.json().get("videos", []):
            files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4"
                     and f.get("width") and f.get("height")]
            good = [f for f in files if min(f["width"], f["height"]) >= 1080] or files
            if not good:
                continue
            f = min(good, key=lambda f: abs(min(f["width"], f["height"]) - 1080))
            out.append(Stock(f"pexels_{v['id']}_{f['id']}", float(v.get("duration", 0)), f["width"],
                             f["height"], f["link"], (v.get("user") or {}).get("name", ""), "Pexels",
                             v.get("image", "")))
        return out

    def _search_pixabay(self, query: str) -> list[Stock]:
        r = httpx.get(PIXABAY_SEARCH, params={"key": get_settings().pixabay_api_key, "q": query[:100],
                                              "video_type": "film", "safesearch": "true", "per_page": 30},
                      timeout=30)
        if r.status_code == 429:
            log.warning("Pixabay: překročen limit požadavků")
            return []
        r.raise_for_status()
        out = []
        for h in r.json().get("hits", []):
            vids = [v for v in (h.get("videos") or {}).values() if v.get("url") and v.get("width")]
            good = [v for v in vids if min(v["width"], v["height"]) >= 1080] or vids
            if not good:
                continue
            v = min(good, key=lambda v: abs(min(v["width"], v["height"]) - 1080))
            thumb = ((h.get("videos") or {}).get("small") or {}).get("thumbnail") or v.get("thumbnail", "")
            out.append(Stock(f"pixabay_{h['id']}_{v['width']}", float(h.get("duration", 0)), v["width"],
                             v["height"], v["url"], h.get("user", ""), "Pixabay", thumb))
        return out

    def _pool(self, kw: str, duration: float) -> list[Stock]:
        """Kandidáti pro klíčové slovo seřazení od nejvhodnějšího (čerstvé, správná orientace, délka)."""
        fetchers = {"pexels": self._search_pexels, "pixabay": self._search_pixabay}
        pool: list[Stock] = []
        for prov in self._providers():
            pool += self._cached_search(prov, kw, fetchers[prov])
        pool = [c for c in pool if c.uid not in self.used and c.duration >= 3]
        if not pool:
            return []
        # Hlavní je pořadí z vyhledávání (relevance). Ostatní jen mírně posouvá – dřív se nedávno
        # použité nebo „špatně“ orientované záběry vyřazovaly úplně, i když k větě seděly nejlíp.
        now = time.time()
        portrait = self.orientation == "portrait"
        recent = self.cfg.stock_reuse_days * 86400
        # nedávno použité seřazené od nejstaršího použití: čím čerstvěji použitý, tím větší postih
        used_recently = sorted((c for c in pool if now - self._stock_mem.get(c.uid, 0) < recent),
                               key=lambda c: self._stock_mem.get(c.uid, 0))
        recency = {c.uid: n for n, c in enumerate(used_recently)}

        def rank(item: tuple[int, Stock]) -> float:
            i, c = item
            score = float(i)
            if (c.height > c.width) == portrait:
                score -= 3  # správná orientace (na šířku se ořízne na střed)
            if c.duration < duration + 0.5:
                score += 5  # krátký záběr by se musel opakovat
            if c.uid in recency:
                score += 8 + 3 * recency[c.uid]  # nedávno použitý: až za podobně vhodnými čerstvými
            return score

        return [c for _, c in sorted(enumerate(pool), key=rank)]

    def candidates(self, keywords: list[str], duration: float, n: int) -> list[Stock]:
        """Až n různých kandidátů s náhledem napříč VŠEMI hledanými výrazy věty (střídavě: nejlepší
        z každého výrazu, pak druhý nejlepší…), ať jeden nepovedený výraz nezablokuje celou větu."""
        pools = [[c for c in self._pool(kw, duration)[:6] if c.thumb] for kw in keywords]
        out: list[Stock] = []
        for rank in range(6):
            for pool in pools:
                if rank < len(pool) and pool[rank].uid not in {x.uid for x in out}:
                    out.append(pool[rank])
                if len(out) >= n:
                    return out
        return out

    def _stock(self, keywords: list[str], duration: float, prefer: list[Stock] | None = None,
               avoid: set[str] | None = None) -> Shot | None:
        # Nejdřív záběry, které při kontrole vybral Claude (v pořadí vhodnosti)
        options = [[c] for c in (prefer or []) if c.uid not in self.used]
        options += [kw for kw in keywords]
        for opt in options:
            if isinstance(opt, list):
                c = opt[0]
            else:
                pool = [c for c in self._pool(opt, duration) if c.uid not in (avoid or ())]  # zamítnuté pryč
                if not pool:
                    continue
                c = pool[0]  # nejrelevantnější; opakování brání `used` a paměť použitých záběrů
            path = self.cache / f"{c.uid}.mp4"
            if not path.exists():
                try:
                    with httpx.stream("GET", c.url, follow_redirects=True, timeout=120) as r:
                        r.raise_for_status()
                        with path.open("wb") as fh:
                            for chunk in r.iter_bytes():
                                fh.write(chunk)
                except httpx.HTTPError as e:
                    log.warning("Stažení záběru %s selhalo: %s", c.uid, e)
                    path.unlink(missing_ok=True)
                    continue
            self.used.add(c.uid)
            self._remember_stock(c.uid, path)
            credit = f"{c.user} ({c.source})" if c.user else c.source
            if credit not in self.credits:
                self.credits.append(credit)
            loop = c.duration < duration + 0.5
            offset = 0.0 if loop else self.rng.uniform(0, max(0.0, c.duration - duration - 0.5))
            return Shot(path, offset, duration, loop=loop, credit=credit)
        return None

    def _remember_stock(self, uid: str, path: Path) -> None:
        now = time.time()
        self._stock_mem[uid] = now
        cutoff = now - 120 * 86400
        self._stock_mem = {k: v for k, v in self._stock_mem.items() if v >= cutoff}
        kv_set(STOCK_MEMORY_KEY, json.dumps(self._stock_mem))
        os.utime(path)  # „naposledy použito“ pro úklid cache (clipper cleanup)
