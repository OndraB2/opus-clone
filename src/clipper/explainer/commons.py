"""Skutečné fotky k wiki dokumentům: obrázky z článku, které jsou na Wikimedia Commons pod volnou licencí.

Obrázky „fair use“ (loga, plakáty) leží jen na anglické Wikipedii, ne na Commons – dotaz na Commons
je proto sám vynechá. Každá fotka nese kredit (autor, licence, odkaz), který jde do popisku videa.
Požadavky jdou postupně s User-Agentem podle pravidel Wikimedie (wiki._headers).
"""

from __future__ import annotations

import hashlib
import html
import logging
import re
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from clipper.config import get_settings

log = logging.getLogger(__name__)

WIKI_API = "https://en.wikipedia.org/w/api.php"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
FREE = ("cc by", "cc-by", "cc0", "public domain", "pd", "attribution", "gfdl", "no restrictions")
SKIP = ("logo", "icon", "signature", "flag of", "coat of arms", "seal of", "symbol", "wordmark", "map of",
        "locator", "commons-", "question_book", "edit-clear", "ambox", "disambig")
MIN_WIDTH = 700


class Photo(BaseModel):
    id: str  # krátké ID pro Claude („P3“)
    file: str  # „File:Elizabeth Holmes 2014.jpg“
    description: str
    url: str  # náhled široký max. 1920 px
    width: int
    height: int
    author: str
    license: str

    @property
    def page(self) -> str:
        return "https://commons.wikimedia.org/wiki/" + quote(self.file.replace(" ", "_"))

    @property
    def credit(self) -> str:
        name = self.file.removeprefix("File:").rsplit(".", 1)[0].replace("_", " ")
        return f"“{name}” – {self.author} – {self.license} – {self.page}"


def _plain(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _get(url: str, params: dict) -> dict:
    from clipper.explainer.wiki import _headers

    r = httpx.get(url, params={"format": "json", "formatversion": 2, **params}, headers=_headers(), timeout=30)
    r.raise_for_status()
    return r.json()


def article_photos(title: str, limit: int = 30) -> list[Photo]:
    """Fotky z článku s volnou licencí na Commons, v pořadí, v jakém jsou v článku."""
    data = _get(WIKI_API, {"action": "query", "prop": "images", "titles": title, "imlimit": 100,
                           "redirects": 1})
    pages = data.get("query", {}).get("pages", [])
    files = [im["title"] for p in pages for im in p.get("images", [])
             if im["title"].lower().endswith((".jpg", ".jpeg", ".png"))
             and not any(s in im["title"].lower() for s in SKIP)]
    photos: list[Photo] = []
    for i in range(0, len(files), 50):
        info = _get(COMMONS_API, {"action": "query", "titles": "|".join(files[i:i + 50]), "prop": "imageinfo",
                                  "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920})
        by_title = {p["title"]: p for p in info.get("query", {}).get("pages", [])}
        for f in files[i:i + 50]:
            p = by_title.get(f) or by_title.get(f.replace("_", " "))
            if not p or p.get("missing") or not p.get("imageinfo"):
                continue  # není na Commons (fair use na en.wikipedii) → nepoužít
            ii = p["imageinfo"][0]
            meta = ii.get("extmetadata") or {}
            lic = _plain((meta.get("LicenseShortName") or {}).get("value", ""))
            if not lic or not any(k in lic.lower() for k in FREE) or "nonfree" in lic.lower():
                continue
            if ii.get("mime") not in ("image/jpeg", "image/png") or ii.get("width", 0) < MIN_WIDTH:
                continue
            desc = _plain((meta.get("ImageDescription") or {}).get("value", ""))[:160]
            author = _plain((meta.get("Artist") or {}).get("value", ""))[:80] or "Unknown author"
            photos.append(Photo(id=f"P{len(photos) + 1}", file=p["title"],
                                description=desc or p["title"].removeprefix("File:").rsplit(".", 1)[0],
                                url=ii.get("thumburl") or ii["url"], width=ii.get("thumbwidth") or ii["width"],
                                height=ii.get("thumbheight") or ii["height"], author=author, license=lic))
            if len(photos) >= limit:
                return photos
    return photos


def download(photo: Photo):
    """Stáhne fotku do cache (data/commons/); vrací cestu, None při chybě."""
    from clipper.explainer.wiki import _headers

    d = get_settings().data_dir / "commons"
    d.mkdir(parents=True, exist_ok=True)
    ext = ".png" if photo.url.lower().endswith(".png") else ".jpg"
    path = d / (hashlib.sha1(photo.url.encode()).hexdigest()[:16] + ext)
    if path.exists():
        return path
    try:
        r = httpx.get(photo.url, headers=_headers(), timeout=60, follow_redirects=True)
        r.raise_for_status()
        path.write_bytes(r.content)
    except httpx.HTTPError as e:
        log.warning("Fotka %s nestažena: %s", photo.file, e)
        return None
    return path


def prompt_list(photos: list[Photo]) -> str:
    """Seznam fotek pro Claude (ID, popis, orientace)."""
    rows = [f"[{p.id}] {p.file.removeprefix('File:')} – {p.description} "
            f"({'portrait' if p.height > p.width else 'landscape'})" for p in photos]
    return "\n".join(rows)
