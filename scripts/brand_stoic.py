"""Branding kanálu „Marble Mind“ (stoicismus): logo, vodoznak, logo s názvem a YouTube banner.

Spuštění:  uv run python scripts/brand_stoic.py
Výstup:    assets/brand/stoic/*.png
Motiv: mramorový antický sloup ve zlatém vavřínovém věnci; tmavé pozadí s jemnými mramorovými žilkami.
Fonty: Cinzel (nápis) a Montserrat (podtitulky) – oba SIL Open Font License (assets/brand/fonts/).
"""

from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "assets" / "brand" / "fonts"
OUT = ROOT / "assets" / "brand" / "stoic"

BG = (20, 19, 17)
BG2 = (32, 30, 27)
GOLD = (232, 194, 122)
GOLD_DARK = (176, 136, 62)
MARBLE = (242, 238, 230)
MARBLE_SHADE = (200, 192, 178)
FLUTE = (172, 163, 147)
GREY = (176, 170, 160)

NAME_A, NAME_B = "MARBLE", "MIND"
TAGLINE = "Ancient Stoic wisdom for modern life. One idea a day."
SUBLINE = "MARCUS AURELIUS  •  EPICTETUS  •  SENECA"


def cinzel(size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONTS / "Cinzel.ttf"), size)
    f.set_variation_by_name(weight)
    return f


def mont(size: int, weight: str = "Medium") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONTS / "Montserrat.ttf"), size)
    f.set_variation_by_name(weight)
    return f


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def vgrad(size: tuple[int, int], top, bottom) -> Image.Image:
    img = Image.new("RGBA", size)
    d = ImageDraw.Draw(img)
    for y in range(size[1]):
        d.line([(0, y), (size[0], y)], fill=lerp(top, bottom, y / max(1, size[1] - 1)) + (255,))
    return img


# ---------------------------------------------------------------- značka: sloup + vavřín

def leaf(cx, cy, length, width, angle, n=24):
    """Vavřínový list: čočka se špičatými konci, střed v (cx, cy), natočený o `angle` (radiány)."""
    half = []
    for i in range(n + 1):
        x = -length / 2 + length * i / n
        half.append((x, width / 2 * (1 - (2 * x / length) ** 2)))  # parabolický profil → špičky
    pts = half + [(x, -y) for x, y in reversed(half)]
    ca, sa = math.cos(angle), math.sin(angle)
    return [(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in pts]


def draw_column(layer: Image.Image, cx: float, top: float, bottom: float, w: float) -> None:
    d = ImageDraw.Draw(layer)
    h = bottom - top
    cap_h, base_h = h * 0.12, h * 0.1
    shaft_top, shaft_bot = top + cap_h, bottom - base_h
    sw_top, sw_bot = w * 0.62, w * 0.7  # mírné zúžení dříku nahoru (entasis)
    # dřík s gradientem
    shaft = vgrad((int(w * 2), int(shaft_bot - shaft_top) + 2), MARBLE, MARBLE_SHADE)
    mask = Image.new("L", shaft.size, 0)
    mx = shaft.size[0] / 2
    ImageDraw.Draw(mask).polygon([(mx - sw_top / 2, 0), (mx + sw_top / 2, 0),
                                  (mx + sw_bot / 2, shaft.size[1]), (mx - sw_bot / 2, shaft.size[1])], fill=255)
    layer.paste(shaft, (int(cx - mx), int(shaft_top)), mask)
    # kanelury
    for k in (-2, -1, 0, 1, 2):
        xt = cx + k * sw_top / 5.2
        xb = cx + k * sw_bot / 5.2
        d.line([(xt, shaft_top + h * 0.02), (xb, shaft_bot - h * 0.02)], fill=FLUTE + (255,),
               width=max(2, int(w * 0.035)))
    # hlavice: echinus (lichoběžník) + abakus (deska)
    d.polygon([(cx - sw_top / 2, shaft_top), (cx + sw_top / 2, shaft_top),
               (cx + w * 0.5, top + cap_h * 0.45), (cx - w * 0.5, top + cap_h * 0.45)], fill=MARBLE + (255,))
    d.rectangle((cx - w * 0.56, top, cx + w * 0.56, top + cap_h * 0.45), fill=MARBLE + (255,))
    # patka: dva stupně
    d.rectangle((cx - w * 0.5, shaft_bot, cx + w * 0.5, shaft_bot + base_h * 0.45), fill=MARBLE_SHADE + (255,))
    d.rectangle((cx - w * 0.6, shaft_bot + base_h * 0.45, cx + w * 0.6, bottom), fill=MARBLE + (255,))


def draw_laurel(layer: Image.Image, cx: float, cy: float, r: float) -> None:
    d = ImageDraw.Draw(layer)
    leaf_len, leaf_w = r * 0.27, r * 0.11
    for side in (-1, 1):
        # větvička od spodu (úhel 100°) nahoru (úhel 250° vlevo / -70° vpravo), mezera nahoře
        n = 11
        for i in range(n):
            a = math.radians(100 + i * 13) if side < 0 else math.radians(80 - i * 13)
            px, py = cx + r * math.cos(a), cy + r * math.sin(a)
            tang = a + (math.pi / 2 if side < 0 else -math.pi / 2)
            col = lerp(GOLD, GOLD_DARK, i / n) + (255,)
            for off in (-1, 1):  # páry listů po obou stranách stonku
                la = tang + off * 0.55 * side
                lx = px + math.cos(la) * leaf_len * 0.45
                ly = py + math.sin(la) * leaf_len * 0.45
                d.polygon(leaf(lx, ly, leaf_len, leaf_w, la), fill=col)
        # stonek
        steps = [math.radians(100 + j * 2) if side < 0 else math.radians(80 - j * 2) for j in range(70)]
        d.line([(cx + r * math.cos(a), cy + r * math.sin(a)) for a in steps], fill=GOLD_DARK + (255,),
               width=max(2, int(r * 0.03)))


def draw_mark(size: int, bg_circle: bool = False) -> Image.Image:
    ss = 4
    S = size * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    if bg_circle:
        ImageDraw.Draw(img).ellipse((0, 0, S - 1, S - 1), fill=BG + (255,))
    scale = 0.86 if bg_circle else 1.0
    r = S * 0.38 * scale
    cx, cy = S / 2, S / 2 + S * 0.01
    draw_laurel(img, cx, cy, r)
    col_h = r * 1.15
    draw_column(img, cx, cy - col_h / 2, cy + col_h / 2, r * 0.62)
    return img.resize((size, size), Image.LANCZOS)


# ---------------------------------------------------------------- texty

def wordmark(height: int) -> Image.Image:
    ss = 2
    H = height * ss
    f = cinzel(int(H * 0.44))
    gap_word = f.getlength(" ")
    wa, wb = f.getlength(NAME_A), f.getlength(NAME_B)
    mark_w = int(H * 0.95)
    gap = int(H * 0.14)
    W = int(mark_w + gap + wa + gap_word + wb + H * 0.1)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    img.alpha_composite(draw_mark(mark_w), (0, (H - mark_w) // 2))
    d = ImageDraw.Draw(img)
    x, y = mark_w + gap, H / 2
    d.text((x, y), NAME_A, font=f, fill=MARBLE, anchor="lm")
    d.text((x + wa + gap_word, y), NAME_B, font=f, fill=GOLD, anchor="lm")
    return img.resize((W // ss, height), Image.LANCZOS)


# ---------------------------------------------------------------- banner

def marble_veins(size: tuple[int, int], seed: int = 7) -> Image.Image:
    """Jemné mramorové žilky (náhodné hladké křivky, rozmazané, nízká průhlednost)."""
    rng = random.Random(seed)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    W, H = size
    for _ in range(14):
        x, y = rng.uniform(-0.1, 1.1) * W, rng.uniform(-0.1, 1.1) * H
        ang = rng.uniform(-0.6, 0.6) + (0 if rng.random() < 0.5 else math.pi)
        pts = []
        for _ in range(60):
            pts.append((x, y))
            ang += rng.uniform(-0.18, 0.18)
            x += math.cos(ang) * W * 0.02
            y += math.sin(ang) * W * 0.02
        col = (MARBLE if rng.random() < 0.6 else GOLD) + (rng.randint(14, 30),)
        d.line(pts, fill=col, width=rng.randint(2, 7), joint="curve")
    return layer.filter(ImageFilter.GaussianBlur(3))


def banner() -> tuple[Image.Image, Image.Image]:
    W, H = 2560, 1440
    ss = 2
    S = (W * ss, H * ss)
    img = vgrad(S, BG, (14, 13, 12))
    glow = Image.new("L", S, 0)
    ImageDraw.Draw(glow).ellipse((S[0] * 0.18, S[1] * 0.36, S[0] * 0.82, S[1] * 0.64), fill=255)
    img.paste(Image.new("RGBA", S, BG2 + (255,)), (0, 0), glow.filter(ImageFilter.GaussianBlur(S[1] * 0.12)))
    img.alpha_composite(marble_veins(S))

    # siluety sloupů vlevo a vpravo za bezpečnou zónou (vidět na počítači / TV)
    cols = Image.new("RGBA", S, (0, 0, 0, 0))
    for x in (0.06, 0.13, 0.87, 0.94):
        draw_column(cols, S[0] * x, S[1] * 0.18, S[1] * 0.82, S[0] * 0.05)
    cols.putalpha(cols.getchannel("A").point(lambda a: a * 0.09))
    img.alpha_composite(cols)

    safe = (507 * ss, 508 * ss, 2053 * ss, 931 * ss)
    cy = (safe[1] + safe[3]) / 2
    d = ImageDraw.Draw(img)

    mark_h = int(340 * ss)
    mark_x = safe[0] + 20 * ss
    img.alpha_composite(draw_mark(mark_h), (int(mark_x), int(cy - mark_h / 2)))

    text_x = mark_x + mark_h + 45 * ss
    max_w = safe[2] - text_x - 10 * ss
    size = 160 * ss
    while True:
        f = cinzel(size)
        gw = f.getlength(" ")
        wa, wb = f.getlength(NAME_A), f.getlength(NAME_B)
        if wa + gw + wb <= max_w:
            break
        size -= 2 * ss
    tag = 40 * ss
    while mont(tag).getlength(TAGLINE) > max_w:
        tag -= ss
    name_y = cy - 30 * ss
    d.text((text_x, name_y), NAME_A, font=f, fill=MARBLE, anchor="ls")
    d.text((text_x + wa + gw, name_y), NAME_B, font=f, fill=GOLD, anchor="ls")
    # tenká zlatá linka pod názvem
    d.line([(text_x + 4 * ss, name_y + 26 * ss), (text_x + 4 * ss + (wa + gw + wb) * 0.35, name_y + 26 * ss)],
           fill=GOLD + (255,), width=3 * ss)
    d.text((text_x + 4 * ss, name_y + 82 * ss), TAGLINE, font=mont(tag), fill=GREY, anchor="ls")
    d.text((text_x + 4 * ss, name_y + 140 * ss), SUBLINE, font=mont(int(tag * 0.7), "Bold"), fill=GOLD,
           anchor="ls")

    final = img.resize((W, H), Image.LANCZOS).convert("RGB")
    prev = final.copy().convert("RGBA")
    o = ImageDraw.Draw(prev)
    o.rectangle((0, 508, W - 1, 931), outline=(80, 200, 255), width=4)
    o.rectangle((507, 508, 2053, 931), outline=(255, 70, 70), width=5)
    return final, prev.convert("RGB")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    avatar = Image.new("RGBA", (800, 800), BG + (255,))
    avatar.alpha_composite(draw_mark(800, bg_circle=True))
    avatar.convert("RGB").save(OUT / "logo_800.png")
    draw_mark(1024).save(OUT / "logo_mark_transparent.png")
    draw_mark(150).save(OUT / "watermark_150.png")
    wm = wordmark(400)
    wm.save(OUT / "wordmark_transparent.png")
    bg = Image.new("RGBA", (wm.width + 160, wm.height + 120), BG + (255,))
    bg.alpha_composite(wm, (80, 60))
    bg.convert("RGB").save(OUT / "wordmark_dark.png")
    b, prev = banner()
    b.save(OUT / "banner_2560x1440.png", optimize=True)
    prev.save(OUT / "banner_preview_zones.png")
    for p in sorted(OUT.glob("*.png")):
        print(p.relative_to(ROOT), Image.open(p).size, f"{p.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
