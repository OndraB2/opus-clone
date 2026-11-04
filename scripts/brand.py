"""Branding kanálu „Distilled Ideas“: logo, vodoznak, logo s názvem a YouTube banner.

Spuštění:  uv run python scripts/brand.py
Výstup:    assets/brand/*.png
Motiv: zvuková vlna podcastu se „destiluje“ do jedné kapky (= jeden nápad), v kapce jiskra nápadu.
Font: Montserrat (SIL Open Font License, assets/brand/fonts/OFL.txt).
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "brand"
FONT = OUT / "fonts" / "Montserrat.ttf"

BG = (14, 15, 18)
BG2 = (24, 26, 32)
YELLOW = (255, 212, 0)
YELLOW_LIGHT = (255, 232, 110)
YELLOW_DARK = (255, 176, 0)
WHITE = (245, 246, 248)
GREY = (170, 175, 186)

NAME_A, NAME_B = "DISTILLED", "IDEAS"
TAGLINE = "Big ideas from the world's best podcasts, distilled into 60 seconds."
SUBLINE = "NEW SHORTS DAILY  •  DEEP DIVES EVERY SUNDAY"


def font(size: int, weight: str = "ExtraBold") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONT), size)
    f.set_variation_by_name(weight)
    return f


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


# ---------------------------------------------------------------- kapka

def drop_points(cx: float, cy: float, h: float, n: int = 600, m: float = 1.15) -> list[tuple[float, float]]:
    """Kapka (teardrop) se špičkou nahoře; (cx, cy) = střed výšky, h = výška."""
    raw = [(math.sin(t) * math.sin(t / 2) ** m, math.cos(t)) for t in
           (2 * math.pi * i / n for i in range(n))]
    return [(cx + x * h / 2, cy - y * h / 2) for x, y in raw]


def star_points(cx: float, cy: float, r_out: float, r_in: float, n: int = 4, rot: float = 0.0):
    pts = []
    for i in range(2 * n):
        r = r_out if i % 2 == 0 else r_in
        a = rot + math.pi * i / n - math.pi / 2
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def draw_mark(size: int, bg_circle: bool = False, glow: bool = True) -> Image.Image:
    """Logo-značka: žlutá kapka s tmavou jiskrou. Kreslí se 4× větší kvůli vyhlazení."""
    ss = 4
    S = size * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    if bg_circle:
        ImageDraw.Draw(img).ellipse((0, 0, S - 1, S - 1), fill=BG + (255,))
    h = S * (0.7 if bg_circle else 0.9)  # v kruhu co největší – čitelné i v 40px avataru
    cx, cy = S / 2, S / 2 + (S * 0.01 if bg_circle else 0)
    pts = drop_points(cx, cy, h)

    if glow:  # jemná žlutá záře za kapkou
        g = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(g).polygon(pts, fill=YELLOW + (110,))
        img.alpha_composite(g.filter(ImageFilter.GaussianBlur(S * 0.05)))

    # výplň s přechodem shora dolů
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    top, bottom = cy - h / 2, cy + h / 2
    for y in range(S):
        t = min(1, max(0, (y - top) / (bottom - top)))
        gd.line([(0, y), (S, y)], fill=lerp(YELLOW_LIGHT, YELLOW_DARK, t) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).polygon(pts, fill=255)
    img.paste(grad, (0, 0), mask)

    # jiskra nápadu v kulaté části kapky
    d = ImageDraw.Draw(img)
    sc_y = cy + h * 0.14
    d.polygon(star_points(cx, sc_y, h * 0.2, h * 0.055), fill=BG + (255,))
    d.polygon(star_points(cx + h * 0.17, sc_y - h * 0.17, h * 0.06, h * 0.018), fill=BG + (255,))
    # odlesk vlevo nahoře (na vlastní vrstvě – ImageDraw by alfu nesmíchal, jen přepsal)
    hl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(hl).arc((cx - h * 0.29, sc_y - h * 0.29, cx + h * 0.29, sc_y + h * 0.29), start=200,
                           end=245, fill=(255, 255, 255, 140), width=max(2, int(h * 0.028)))
    img.alpha_composite(hl)
    return img.resize((size, size), Image.LANCZOS)


# ---------------------------------------------------------------- texty

def wordmark(height: int, with_mark: bool = True) -> Image.Image:
    """Logo s názvem: kapka + DISTILLED (bílá) IDEAS (žlutá), průhledné pozadí."""
    ss = 2
    H = height * ss
    f = font(int(H * 0.42))
    wa = f.getlength(NAME_A + " ")
    wb = f.getlength(NAME_B)
    mark_w = int(H * 0.95) if with_mark else 0
    gap = int(H * 0.12) if with_mark else 0
    W = int(mark_w + gap + wa + wb + H * 0.1)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if with_mark:
        img.alpha_composite(draw_mark(mark_w, glow=False), (0, (H - mark_w) // 2))
    d = ImageDraw.Draw(img)
    x = mark_w + gap
    y = H / 2
    d.text((x, y), NAME_A + " ", font=f, fill=WHITE, anchor="lm")
    d.text((x + wa, y), NAME_B, font=f, fill=YELLOW, anchor="lm")
    return img.resize((W // ss, height), Image.LANCZOS)


# ---------------------------------------------------------------- banner

def banner() -> tuple[Image.Image, Image.Image]:
    """YouTube banner 2560×1440. Bezpečná zóna (vidět všude) = 1546×423 uprostřed."""
    W, H = 2560, 1440
    ss = 2
    S = (W * ss, H * ss)
    img = Image.new("RGBA", S, BG + (255,))
    d = ImageDraw.Draw(img)

    # pozadí: jemná vodorovná záře uprostřed (pás, který se ukazuje na počítači)
    glow = Image.new("L", S, 0)
    ImageDraw.Draw(glow).ellipse((S[0] * 0.15, S[1] * 0.38, S[0] * 0.85, S[1] * 0.62), fill=255)
    glow = glow.filter(ImageFilter.GaussianBlur(S[1] * 0.12))
    img.paste(Image.new("RGBA", S, BG2 + (255,)), (0, 0), glow)

    safe = (507 * ss, 508 * ss, 2053 * ss, 931 * ss)
    cy = (safe[1] + safe[3]) / 2

    # značka (kapka) vlevo v bezpečné zóně
    mark_h = int(330 * ss)
    mark_x = safe[0] + 10 * ss
    mark = draw_mark(mark_h)
    img.alpha_composite(mark, (int(mark_x), int(cy - mark_h / 2)))
    drop_left = mark_x + mark_h * 0.18

    # zvuková vlna podcastu vtékající do kapky (zleva přes celou šířku, slábne směrem ven)
    layer = Image.new("RGBA", S, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    bar_w, gap = 16 * ss, 12 * ss
    x = drop_left - gap - bar_w
    i = 0
    while x > 0:
        dist = (drop_left - x) / drop_left  # 0 u kapky → 1 na kraji
        amp = (0.25 + 0.75 * abs(math.sin(i * 0.47) * math.cos(i * 0.13 + 1.3))) * (1 - 0.55 * dist)
        amp *= min(1.0, 0.35 + dist * 3)  # těsně u kapky se vlna „zužuje“ do jednoho bodu
        bh = 300 * ss * amp
        alpha = int(255 * (1 - dist) ** 1.4)
        ld.rounded_rectangle((x, cy - bh / 2, x + bar_w, cy + bh / 2), radius=bar_w / 2,
                             fill=YELLOW + (alpha,))
        x -= bar_w + gap
        i += 1

    # název a podtitulek vpravo od kapky – zmenšuje se, dokud se nevejde do bezpečné zóny
    text_x = mark_x + mark_h * 0.82 + 50 * ss
    max_w = safe[2] - text_x - 10 * ss
    size = 170 * ss
    while True:
        f = font(size)
        wa, wb = f.getlength(NAME_A + " "), f.getlength(NAME_B)
        if wa + wb <= max_w:
            break
        size -= 2 * ss
    tag_size = 40 * ss
    while font(tag_size, "Medium").getlength(TAGLINE) > max_w:
        tag_size -= ss
    ft, fs = font(tag_size, "Medium"), font(int(tag_size * 0.72), "Bold")
    name_y = cy - 35 * ss
    d.text((text_x, name_y), NAME_A + " ", font=f, fill=WHITE, anchor="ls")
    d.text((text_x + wa, name_y), NAME_B, font=f, fill=YELLOW, anchor="ls")
    d.text((text_x + 4 * ss, name_y + 62 * ss), TAGLINE, font=ft, fill=GREY, anchor="ls")
    d.text((text_x + 4 * ss, name_y + 125 * ss), SUBLINE, font=fs, fill=YELLOW, anchor="ls")

    # vpravo za bezpečnou zónou: rozptýlené malé kapky (vidět jen na TV / širokém displeji)
    for k in range(9):
        px = S[0] * (0.84 + 0.05 * math.sin(k * 2.1)) + k * 18 * ss
        py = S[1] * (0.2 + 0.07 * k)
        dh = (40 + 25 * ((k * 7) % 3)) * ss
        a = 35 + 18 * (k % 3)
        ld.polygon(drop_points(px, py, dh, n=120), fill=YELLOW + (a,))
    img.alpha_composite(layer)

    final = img.resize((W, H), Image.LANCZOS).convert("RGB")

    # náhled s vyznačenými zónami (TV celé, desktop pás, bezpečná zóna)
    prev = final.copy().convert("RGBA")
    o = ImageDraw.Draw(prev)
    o.rectangle((0, 508, W - 1, 931), outline=(80, 200, 255), width=4)  # desktop (max)
    o.rectangle((507, 508, 2053, 931), outline=(255, 70, 70), width=5)  # bezpečná zóna (mobil)
    return final, prev.convert("RGB")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    # Profilový obrázek: YouTube ho ořízne do kruhu → kapka uprostřed na tmavém kruhu
    avatar = Image.new("RGBA", (800, 800), BG + (255,))
    avatar.alpha_composite(draw_mark(800, bg_circle=True))
    avatar.convert("RGB").save(OUT / "logo_800.png")
    draw_mark(1024, glow=False).save(OUT / "logo_mark_transparent.png")
    draw_mark(150, glow=False).save(OUT / "watermark_150.png")  # YouTube „Branding watermark“
    wordmark(400).save(OUT / "wordmark_transparent.png")
    wm_dark = wordmark(400)
    bg = Image.new("RGBA", (wm_dark.width + 160, wm_dark.height + 120), BG + (255,))
    bg.alpha_composite(wm_dark, (80, 60))
    bg.convert("RGB").save(OUT / "wordmark_dark.png")
    b, prev = banner()
    b.save(OUT / "banner_2560x1440.png", optimize=True)
    prev.save(OUT / "banner_preview_zones.png")
    for p in sorted(OUT.glob("*.png")):
        print(p.relative_to(ROOT), Image.open(p).size, f"{p.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
