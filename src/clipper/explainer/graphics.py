"""Animované infografiky přes záběr: počítadlo, srovnání, časová osa.

Claude ve scénáři jen vybere šablonu a dodá čísla (scripts.Graphic); tady se vykreslí snímky
s průhledností (PNG). Kreslí se jen úvodní animace (~1 s); ffmpeg poslední snímek podrží
a na konci ho rozpustí (compose).
"""

from __future__ import annotations

import logging
import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from clipper.config import ClientConfig

log = logging.getLogger(__name__)

FPS = 30
ANIM = 1.0  # délka úvodní animace (s); zbytek je statický
GREY = (184, 190, 200, 255)
WHITE = (255, 255, 255, 255)
SHADOW = (0, 0, 0, 200)


def _ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3  # ease-out cubic


def _rgb(hex_color: str) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255


@lru_cache(maxsize=64)
def _font_at(path: str, weight: str, size: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(path, size)
    try:
        font.set_variation_by_name(weight)
    except (OSError, ValueError):
        pass  # statický font
    return font


def _fmt(value: float, decimals: int) -> str:
    return f"{value:,.{decimals}f}"


def compact(g) -> tuple[list[float], str, int]:
    """Velká čísla bez vlastní jednotky zkrátí: 383 285 000 000 → 383,3 + „B“ (vejde se na obrazovku)."""
    values = [i.value for i in g.items]
    top = max(abs(v) for v in values)
    if g.suffix.strip() or top < 1e6:
        return values, g.suffix, max(_decimals(v) for v in values)
    div, unit = next((d, u) for d, u in ((1e12, "T"), (1e9, "B"), (1e6, "M")) if top >= d)
    values = [v / div for v in values]
    return values, unit, 0 if all(float(round(v, 1)).is_integer() for v in values) else 1


def _decimals(value: float) -> int:
    return 0 if float(value).is_integer() else (1 if abs(value * 10 - round(value * 10)) < 1e-6 else 2)


class _Canvas:
    def __init__(self, cfg: ClientConfig, width: int, height: int, color: str):
        self.w, self.h = width, height
        # měřítko vůči 1080 px; na výšku větší – na telefonu musí grafika přečíst i letmý pohled
        self.u = min(width, height) / 1080 * (1.3 if height > width else 1.0)
        self.accent = _rgb(color)
        tc = cfg.explainer.thumbnail
        self.font_path, self.weight, self.upper = str(tc.font), tc.font_weight, tc.uppercase
        # svislý střed grafiky: nad titulky (shorty mají titulky ve 62 % výšky, dlouhá videa dole)
        self.cy = int(height * (0.36 if height > width else 0.42))

    def font(self, size: float) -> ImageFont.FreeTypeFont:
        return _font_at(self.font_path, self.weight, max(8, int(size * self.u)))

    def fit(self, text: str, size: float, max_w: float) -> ImageFont.FreeTypeFont:
        f = self.font(size)
        while f.getlength(text) > max_w and size > 20:
            size *= 0.92
            f = self.font(size)
        return f

    def wrap(self, text: str, font: ImageFont.FreeTypeFont, max_w: float, max_lines: int = 2) -> list[str]:
        lines, cur = [], ""
        for word in text.split():
            if cur and font.getlength(f"{cur} {word}") > max_w:
                lines.append(cur)
                cur = word
            else:
                cur = f"{cur} {word}".strip()
        if cur:
            lines.append(cur)
        return lines[:max_lines]

    def text(self, d: ImageDraw.ImageDraw, xy, text: str, font, fill, anchor="mm"):
        sw = max(2, int(5 * self.u))
        d.text((xy[0] + 3 * self.u, xy[1] + 4 * self.u), text, font=font, fill=SHADOW, anchor=anchor,
               stroke_width=sw, stroke_fill=SHADOW)
        d.text(xy, text, font=font, fill=fill, anchor=anchor, stroke_width=sw, stroke_fill=(0, 0, 0, 255))

    def caption(self, d, title: str, y: float):
        if not title:
            return
        t = title.upper() if self.upper else title
        f = self.fit(t, 50, self.w * 0.8)
        self.text(d, (self.w / 2, y), t, f, self.accent)


def _counter(c: _Canvas, d: ImageDraw.ImageDraw, g, p: float):
    item = g.items[0]
    (value,), suffix, dec = compact(g)
    final = f"{g.prefix}{_fmt(value, dec)}{suffix}"
    num_font = c.fit(final, 250, c.w * 0.86)  # velikost podle konečné hodnoty → číslo „neskáče“
    shown = f"{g.prefix}{_fmt(value * p, dec)}{suffix}"
    c.caption(d, g.title, c.cy - 210 * c.u)
    c.text(d, (c.w / 2, c.cy), shown, num_font, c.accent)
    bar = 140 * c.u * _ease(p * 1.4)
    d.rounded_rectangle((c.w / 2 - bar / 2, c.cy + 120 * c.u, c.w / 2 + bar / 2, c.cy + 132 * c.u),
                        radius=int(6 * c.u), fill=c.accent)
    lf = c.font(58)
    for i, ln in enumerate(c.wrap(item.label, lf, c.w * 0.82)):
        c.text(d, (c.w / 2, c.cy + (200 + i * 70) * c.u), ln, lf, WHITE)


def _compare(c: _Canvas, d: ImageDraw.ImageDraw, g, p: float):
    items = g.items[:2]
    values, suffix, dec = compact(g)
    values = values[:2]
    top = max(abs(v) for v in values) or 1
    finals = [f"{g.prefix}{_fmt(v, dec)}{suffix}" for v in values]
    x0 = c.w * 0.08
    vf = c.font(64)
    widest = max(vf.getlength(f) for f in finals)
    if widest > c.w * 0.4:  # hodně dlouhá hodnota → menší písmo
        vf = c.fit(max(finals, key=len), 64, c.w * 0.4)
        widest = max(vf.getlength(f) for f in finals)
    # sloupec + hodnota za ním se musí vejít do obrazu
    max_bar = min(c.w * (0.52 if c.h > c.w else 0.5), c.w - x0 - 54 * c.u - widest)
    bar_h, gap = 78 * c.u, 210 * c.u
    y = c.cy - gap / 2 - 40 * c.u
    c.caption(d, g.title, y - 150 * c.u)
    lf = c.font(54)
    for k, item in enumerate(items):
        q = _ease((p - 0.15 * k) / 0.85)  # druhý sloupec o chvilku později
        color = c.accent if k == 0 else GREY
        c.text(d, (x0, y), item.label, c.fit(item.label, 54, c.w * 0.82) if lf.getlength(item.label) > c.w * 0.82
               else lf, WHITE, anchor="ls")
        width = max(bar_h * 0.3, max_bar * abs(values[k]) / top * q)
        by = y + 22 * c.u
        d.rounded_rectangle((x0, by, x0 + width, by + bar_h), radius=int(14 * c.u), fill=color)
        val = f"{g.prefix}{_fmt(values[k] * q, dec)}{suffix}"
        c.text(d, (x0 + width + 24 * c.u, by + bar_h / 2), val, vf, color, anchor="lm")
        y += gap


def _timeline(c: _Canvas, d: ImageDraw.ImageDraw, g, p: float):
    items = sorted(g.items[:4], key=lambda i: i.value)
    n = len(items)
    step = (165 if c.h > c.w else 150) * c.u
    y0 = c.cy - step * (n - 1) / 2
    x = c.w * (0.2 if c.h > c.w else 0.32)
    c.caption(d, g.title, y0 - 140 * c.u)
    line_end = y0 + step * (n - 1) * _ease(p)
    d.rectangle((x - 4 * c.u, y0, x + 4 * c.u, line_end), fill=(255, 255, 255, 170))
    yf, lf = c.font(66), c.font(48)
    for k, item in enumerate(items):
        q = _ease((p - k / max(1, n)) * 2.2)  # body se objevují postupně
        if q <= 0:
            continue
        y = y0 + step * k
        r = 20 * c.u * (0.6 + 0.4 * q)
        d.ellipse((x - r, y - r, x + r, y + r), fill=c.accent, outline=(0, 0, 0, 255), width=int(4 * c.u))
        tx = x + 50 * c.u + (1 - q) * 40 * c.u
        alpha = int(255 * q)
        year = str(int(round(item.value)))
        c.text(d, (tx, y - 6 * c.u), year, yf, (*c.accent[:3], alpha), anchor="ls")
        c.text(d, (tx, y + 50 * c.u), item.label, c.fit(item.label, 48, c.w - tx - 40 * c.u)
               if lf.getlength(item.label) > c.w - tx - 40 * c.u else lf, (255, 255, 255, alpha), anchor="ls")


TEMPLATES = {"counter": (_counter, 1), "compare": (_compare, 2), "timeline": (_timeline, 2)}


def valid(g) -> bool:
    """Šablona má dost položek a čísla dávají smysl (jinak se grafika přeskočí)."""
    if g is None or g.kind not in TEMPLATES:
        return False
    need = TEMPLATES[g.kind][1]
    if len(g.items) < need or any(not math.isfinite(i.value) for i in g.items):
        return False
    if g.kind == "timeline":
        return all(1000 <= i.value <= 2100 for i in g.items)
    return True


def render(cfg: ClientConfig, g, width: int, height: int, color: str, out_dir: Path) -> Path | None:
    """Vykreslí snímky úvodní animace do out_dir/f_000.png…; vrací vzor cesty pro ffmpeg."""
    if not valid(g):
        log.warning("Infografika %s přeskočena (neplatná data)", getattr(g, "kind", "?"))
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    c = _Canvas(cfg, width, height, color)
    draw_fn = TEMPLATES[g.kind][0]
    frames = int(ANIM * FPS)
    for n in range(frames):
        t = n / FPS
        a = _ease(t / 0.25)  # náběh: ztmavení pozadí + vyjetí obsahu
        p = _ease((t - 0.1) / (ANIM - 0.25))
        img = Image.new("RGBA", (width, height), (0, 0, 0, int(150 * a)))
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw_fn(c, ImageDraw.Draw(layer), g, p)
        if a < 1:
            alpha = layer.getchannel("A").point(lambda v, a=a: int(v * a))
            layer.putalpha(alpha)
            layer = layer.transform(layer.size, Image.AFFINE, (1, 0, 0, 0, 1, -int((1 - a) * 40 * c.u)))
        img.alpha_composite(layer)
        img.save(out_dir / f"f_{n:03d}.png", compress_level=1)
    return out_dir / "f_%03d.png"


# ---------------------------------------------------------------- karty kapitol a popisky jmen

def _frames(width: int, height: int, out_dir: Path, draw, dim: int) -> Path:
    """Společná smyčka: úvodní animace (ztmavení `dim`, vyjetí obsahu), snímky do out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for n in range(int(ANIM * FPS)):
        t = n / FPS
        a = _ease(t / 0.3)
        img = Image.new("RGBA", (width, height), (0, 0, 0, int(dim * a)))
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw(ImageDraw.Draw(layer), _ease((t - 0.05) / (ANIM - 0.3)))
        if a < 1:
            layer.putalpha(layer.getchannel("A").point(lambda v, a=a: int(v * a)))
        img.alpha_composite(layer)
        img.save(out_dir / f"f_{n:03d}.png", compress_level=1)
    return out_dir / "f_%03d.png"


def render_chapter(cfg: ClientConfig, number: int, title: str, width: int, height: int, color: str,
                   out_dir: Path) -> Path:
    """Karta kapitoly přes ztmavený záběr: „CHAPTER 2“ + název."""
    c = _Canvas(cfg, width, height, color)
    cy = height * 0.46
    label = f"CHAPTER {number}" if c.upper else f"Chapter {number}"
    t = title.upper() if c.upper else title
    tf = c.fit(t, 110, width * 0.84) if c.font(110).getlength(t) <= width * 1.6 else c.font(80)
    lines = c.wrap(t, tf, width * 0.84, max_lines=2)

    def draw(d, p):
        off = (1 - p) * 30 * c.u
        c.text(d, (width / 2, cy - 120 * c.u + off), label, c.font(44), c.accent)
        bar = 160 * c.u * p
        d.rounded_rectangle((width / 2 - bar / 2, cy - 78 * c.u, width / 2 + bar / 2, cy - 68 * c.u),
                            radius=int(5 * c.u), fill=c.accent)
        for i, ln in enumerate(lines):
            c.text(d, (width / 2, cy + (10 + i * tf.size * 1.12) + off), ln, tf, WHITE)
    return _frames(width, height, out_dir, draw, dim=175)


def render_lower_third(cfg: ClientConfig, name: str, detail: str, width: int, height: int, color: str,
                       out_dir: Path) -> Path:
    """Popisek jména vlevo dole (nad titulky): pruh v barvě kanálu, jméno a role/rok."""
    c = _Canvas(cfg, width, height, color)
    nf, df = c.fit(name, 54, width * 0.42), c.fit(detail, 34, width * 0.42)
    x0 = width * 0.05
    y0 = height * (0.62 if width > height else 0.70)
    w = max(nf.getlength(name), df.getlength(detail) if detail else 0) + 70 * c.u
    h = (130 if detail else 90) * c.u

    def draw(d, p):
        shown = w * p
        d.rounded_rectangle((x0, y0, x0 + max(12 * c.u, shown), y0 + h), radius=int(10 * c.u),
                            fill=(10, 10, 12, 190))
        d.rectangle((x0, y0, x0 + 10 * c.u, y0 + h), fill=c.accent)
        if p > 0.35:  # text až když panel vyjel
            q = min(1.0, (p - 0.35) / 0.4)
            d.text((x0 + 34 * c.u, y0 + 22 * c.u), name, font=nf, fill=(255, 255, 255, int(255 * q)), anchor="lt")
            if detail:
                d.text((x0 + 34 * c.u, y0 + 84 * c.u), detail, font=df, fill=(*GREY[:3], int(255 * q)), anchor="lt")
    return _frames(width, height, out_dir, draw, dim=0)
