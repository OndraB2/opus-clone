"""Miniatura dlouhého videa (1280×720): výrazná fotka k tématu + 2–4 slova velkým písmem.

Text a hledané výrazy navrhne Claude (≈ 0,01 $). Pozadí je stock fotka (Pixabay/Pexels, licence
bez povinného uvedení autora); když žádná není, vezme se záběr z videa nad pásmem titulků.
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
from pydantic import BaseModel, Field

from clipper import claude
from clipper.config import ClientConfig, get_settings
from clipper.download import probe

log = logging.getLogger(__name__)

W, H = 1280, 720
MAX_BYTES = 2 * 1024 * 1024  # limit YouTube / Upload-Post
PIXABAY_IMAGES = "https://pixabay.com/api/"
PEXELS_PHOTOS = "https://api.pexels.com/v1/search"


class ThumbIdea(BaseModel):
    text: str = Field(description="2-4 punchy words for the thumbnail, max 24 characters, e.g. '$9 BILLION LIE'")
    accent: str = Field(description="The single most striking word from `text`, shown in the accent colour")
    queries: list[str] = Field(description="3 concrete stock-photo search terms (objects/places/moods, "
                                           "no names of real people or brands), best first")


SYSTEM = """You design YouTube thumbnails for a faceless documentary channel. Given a video's \
title and description, write the thumbnail text and stock-photo search terms.

Thumbnail text rules:
- 2-4 words, max 24 characters. It must ADD curiosity to the title, not repeat it word for word.
- Concrete and emotional: numbers, money, stakes, a twist ("$9 BILLION LIE", "THEY ALL BELIEVED HER").
- Honest: nothing the video does not deliver.

Photo search terms: things a stock site actually has (a lab with test tubes, a dark boardroom, \
stacks of cash, a broken glass) - dramatic, high-contrast, no real people's names or logos."""


def idea(title: str, description: str) -> ThumbIdea:
    user = f"Title: {title}\n\nDescription: {description[:1500]}"
    return claude.parse(SYSTEM, user, ThumbIdea, label="miniatura", max_tokens=2000)


# ---------------------------------------------------------------- pozadí

def _search_pixabay(q: str) -> list[str]:
    key = get_settings().pixabay_api_key
    if not key:
        return []
    r = httpx.get(PIXABAY_IMAGES, params={"key": key, "q": q[:100], "image_type": "photo",
                                          "orientation": "horizontal", "min_width": W, "safesearch": "true",
                                          "order": "popular", "per_page": 10}, timeout=30)
    r.raise_for_status()
    return [h["largeImageURL"] for h in r.json().get("hits", []) if h.get("largeImageURL")]


def _search_pexels(q: str) -> list[str]:
    key = get_settings().pexels_api_key
    if not key:
        return []
    r = httpx.get(PEXELS_PHOTOS, headers={"Authorization": key},
                  params={"query": q, "orientation": "landscape", "per_page": 10}, timeout=30)
    r.raise_for_status()
    return [p["src"].get("large2x") or p["src"]["original"] for p in r.json().get("photos", [])]


def stock_photo(queries: list[str]) -> Image.Image | None:
    for q in queries:
        for search in (_search_pixabay, _search_pexels):
            try:
                urls = search(q)
            except httpx.HTTPError as e:
                log.warning("Miniatura: hledání fotky '%s' selhalo: %s", q, e)
                continue
            for url in urls[:3]:
                try:
                    r = httpx.get(url, timeout=60, follow_redirects=True)
                    r.raise_for_status()
                    img = Image.open(BytesIO(r.content)).convert("RGB")
                except Exception as e:  # noqa: BLE001
                    log.warning("Miniatura: fotku se nepodařilo stáhnout: %s", e)
                    continue
                if img.width >= 960:
                    log.info("Miniatura: fotka pro '%s'", q)
                    return img
    return None


def video_frame(video: Path) -> Image.Image | None:
    """Záběr z videa (ve třetině délky) bez spodního pásma s titulky."""
    try:
        at = probe(video)["duration"] * 0.33
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "f.jpg"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.1f}", "-i", str(video),
                            "-frames:v", "1", "-q:v", "2", str(out)], check=True)
            img = Image.open(out).convert("RGB")
            img.load()
    except Exception as e:  # noqa: BLE001
        log.warning("Miniatura: záběr z videa selhal: %s", e)
        return None
    return img.crop((0, 0, img.width, int(img.height * 0.76)))  # titulky jsou kolem 86 % výšky


def _cover(img: Image.Image) -> Image.Image:
    scale = max(W / img.width, H / img.height)
    img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    x, y = (img.width - W) // 2, (img.height - H) // 2
    return img.crop((x, y, x + W, y + H))


# ---------------------------------------------------------------- kompozice

def _font(cfg: ClientConfig, size: int) -> ImageFont.FreeTypeFont:
    tc = cfg.explainer.thumbnail
    font = ImageFont.truetype(str(tc.font), size)
    try:
        font.set_variation_by_name(tc.font_weight)
    except (OSError, ValueError):
        pass  # statický font
    return font


def _wrap(words: list[str], font: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    lines: list[str] = []
    for w in words:
        if lines and font.getlength(f"{lines[-1]} {w}") <= max_w:
            lines[-1] += f" {w}"
        else:
            lines.append(w)
    return lines


def _layout(cfg: ClientConfig, text: str, max_w: int, max_h: int, max_lines: int = 3,
            sizes: range = range(190, 70, -6)) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    """Největší písmo, při kterém se text vejde do `max_lines` řádků v daném prostoru."""
    words = text.split()
    for size in sizes:
        font = _font(cfg, size)
        lines = _wrap(words, font, max_w)
        if len(lines) <= max_lines and all(font.getlength(ln) <= max_w for ln in lines) \
                and len(lines) * size * 1.02 <= max_h:
            return font, lines
    font = _font(cfg, sizes[-1])
    return font, _wrap(words, font, max_w)


def compose_thumbnail(cfg: ClientConfig, bg: Image.Image | None, text: str, accent: str, out: Path) -> Path:
    tc = cfg.explainer.thumbnail
    color = cfg.color or "#FFD400"
    if tc.uppercase:
        text, accent = text.upper(), accent.upper()

    if bg is None:  # nouzově: tmavý přechod
        bg = Image.new("RGB", (W, H), "#15171c")
    img = _cover(bg)
    img = ImageEnhance.Color(ImageEnhance.Contrast(img).enhance(1.12)).enhance(1.15)

    # tmavý přechod zleva → text čitelný na jakékoli fotce
    shade = Image.new("L", (W, 1))
    for x in range(W):
        t = x / W
        shade.putpixel((x, 0), int(235 * max(0.0, 1 - t / 0.78) ** 1.3 + 40))
    shade = shade.resize((W, H))
    img = Image.composite(Image.new("RGB", (W, H), "black"), img, shade)

    margin, max_w = 72, int(W * 0.62)
    font, lines = _layout(cfg, text, max_w, int(H * 0.70))
    size = font.size
    line_h = int(size * 1.02)
    block_h = line_h * len(lines)
    y0 = (H - block_h) // 2 + int(size * 0.08)

    # akcentový pruh nad textem
    draw = ImageDraw.Draw(img)
    draw.rectangle((margin, y0 - 34, margin + 120, y0 - 20), fill=color)

    # stín pod textem
    shadow = Image.new("L", (W, H), 0)
    sd = ImageDraw.Draw(shadow)
    for i, ln in enumerate(lines):
        sd.text((margin + 6, y0 + i * line_h + 8), ln, font=font, fill=200)
    shadow = shadow.filter(ImageFilter.GaussianBlur(10))
    img = Image.composite(Image.new("RGB", (W, H), "black"), img, shadow)

    draw = ImageDraw.Draw(img)
    acc = {w.strip(".,!?:;\"'") for w in accent.split()}
    stroke = max(4, size // 22)
    for i, ln in enumerate(lines):
        x, y = margin, y0 + i * line_h
        for w in ln.split(" "):
            fill = color if w.strip(".,!?:;\"'") in acc else "#FFFFFF"
            draw.text((x, y), w, font=font, fill=fill, stroke_width=stroke, stroke_fill="#000000")
            x += font.getlength(w + " ")

    if tc.logo and Path(tc.logo).exists():
        logo = Image.open(tc.logo).convert("RGBA")
        logo.thumbnail((104, 104), Image.LANCZOS)
        img.paste(logo, (W - logo.width - 36, H - logo.height - 32), logo)

    out.parent.mkdir(parents=True, exist_ok=True)
    for q in (92, 85, 75, 65):
        img.save(out, "JPEG", quality=q, optimize=True, progressive=True)
        if out.stat().st_size <= MAX_BYTES:
            break
    return out


def make_thumbnail(cfg: ClientConfig, video: Path, title: str, description: str,
                   text: str | None = None) -> Path:
    """Vyrobí miniaturu vedle videa (thumbnail.jpg). `text` přepíše návrh Claude."""
    plan = idea(title, description)
    if text:
        plan.text, plan.accent = text, text.split()[-1]
    bg = stock_photo(plan.queries) or video_frame(video)
    out = compose_thumbnail(cfg, bg, plan.text, plan.accent, video.parent / "thumbnail.jpg")
    log.info("Miniatura: „%s“ → %s", plan.text, out)
    return out


# ---------------------------------------------------------------- cover pro Instagram Reels

CW, CH = 1080, 1920
SAFE_H = CW * 4 // 3  # mřížka profilu ořízne Reel na 3:4 kolem středu → text jen sem


def extract_frame(src: Path, at: float) -> Image.Image | None:
    try:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "f.jpg"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, at):.2f}", "-i", str(src),
                            "-frames:v", "1", "-q:v", "2", str(out)], check=True)
            img = Image.open(out).convert("RGB")
            img.load()
            return img
    except Exception as e:  # noqa: BLE001
        log.warning("Cover: snímek z %s selhal: %s", src.name, e)
        return None


def _accent_word(text: str) -> str:
    """Bez Claude: slovo s číslem/měnou, jinak nejdelší slovo."""
    words = [w.strip(".,!?:;\"'") for w in text.split()]
    return next((w for w in words if any(ch.isdigit() or ch in "$€£%" for ch in w)), max(words, key=len, default=""))


def compose_cover(cfg: ClientConfig, bg: Image.Image | None, title: str, out: Path) -> Path:
    """Cover 1080×1920: čistý záběr z videu + název uprostřed (čitelný i v mřížce profilu 3:4)."""
    tc = cfg.explainer.thumbnail
    color = cfg.color or "#FFD400"
    text = title.upper() if tc.uppercase else title
    accent = _accent_word(text)

    if bg is None:
        bg = Image.new("RGB", (CW, CH), "#15171c")
    scale = max(CW / bg.width, CH / bg.height)
    img = bg.resize((round(bg.width * scale), round(bg.height * scale)), Image.LANCZOS)
    x, y = (img.width - CW) // 2, (img.height - CH) // 2
    img = img.crop((x, y, x + CW, y + CH))
    img = ImageEnhance.Color(ImageEnhance.Contrast(img).enhance(1.1)).enhance(1.1)
    img = Image.blend(img, Image.new("RGB", (CW, CH), "black"), 0.45)  # ztmavit → text vynikne

    max_w = CW - 2 * 90
    font, lines = _layout(cfg, text, max_w, int(SAFE_H * 0.62), max_lines=6, sizes=range(150, 60, -4))
    size = font.size
    line_h = int(size * 1.08)
    block_h = line_h * len(lines)
    y0 = (CH - block_h) // 2

    draw = ImageDraw.Draw(img)
    draw.rectangle((CW // 2 - 70, y0 - 50, CW // 2 + 70, y0 - 36), fill=color)

    shadow = Image.new("L", (CW, CH), 0)
    sd = ImageDraw.Draw(shadow)
    for i, ln in enumerate(lines):
        sd.text(((CW - font.getlength(ln)) / 2 + 5, y0 + i * line_h + 7), ln, font=font, fill=210)
    img = Image.composite(Image.new("RGB", (CW, CH), "black"), img, shadow.filter(ImageFilter.GaussianBlur(10)))

    draw = ImageDraw.Draw(img)
    stroke = max(3, size // 24)
    for i, ln in enumerate(lines):
        x = (CW - font.getlength(ln)) / 2
        for w in ln.split(" "):
            fill = color if accent and w.strip(".,!?:;\"'") == accent else "#FFFFFF"
            draw.text((x, y0 + i * line_h), w, font=font, fill=fill, stroke_width=stroke, stroke_fill="#000000")
            x += font.getlength(w + " ")

    if tc.logo and Path(tc.logo).exists():
        logo = Image.open(tc.logo).convert("RGBA")
        logo.thumbnail((120, 120), Image.LANCZOS)
        ly = min(y0 + block_h + 60, (CH + SAFE_H) // 2 - logo.height - 40)
        img.paste(logo, ((CW - logo.width) // 2, ly), logo)

    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=90, optimize=True, progressive=True)
    return out


def make_cover(cfg: ClientConfig, frame_src: dict | None, video: Path, title: str) -> Path:
    """Cover vedle shortu (short_N.cover.jpg). `frame_src` = {"path", "at"} čistého záběru bez titulků."""
    bg = extract_frame(Path(frame_src["path"]), frame_src["at"]) if frame_src else None
    out = compose_cover(cfg, bg, title, video.with_suffix(".cover.jpg"))
    log.info("Cover: %s", out.name)
    return out
