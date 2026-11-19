"""Branding kanálu „The Asterisk“ (@TheAsteriskMoney): logo, vodoznak, logo s názvem a YouTube banner.

Spuštění:  uv run python scripts/brand_asterisk.py
Výstup:    assets/brand/asterisk/*.png
Motiv: hvězdička `*`, která v každé reklamě odkazuje na drobné písmo s háčkem. Kanál ten háček najde.
Písma: Archivo Black (název, titulky) a Montserrat (podtitulky), obě SIL Open Font License.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "brand" / "asterisk"
HEAD_FONT = ROOT / "assets" / "brand" / "fonts" / "subtitles" / "ArchivoBlack-Regular.ttf"
BODY_FONT = ROOT / "assets" / "brand" / "fonts" / "Montserrat.ttf"

BG = (11, 18, 32)  # tmavě modrá (#0B1220)
MINT = (46, 230, 166)  # #2EE6A6 – barva kanálu
MINT_DARK = (24, 170, 120)
WHITE = (240, 244, 250)
GREY = (150, 162, 182)
LINE = (70, 86, 112)  # řádky „drobného písma“ v pozadí banneru

NAME_A, NAME_B = "THE", "ASTERISK"
TAGLINE = "Every money story has a catch. We find it."
SUBLINE = "NEW SHORTS DAILY  •  DOCUMENTARIES EVERY WEEK"


def head(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(HEAD_FONT), size)


def body(size: int, weight: str = "Medium") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(BODY_FONT), size)
    f.set_variation_by_name(weight)
    return f


# ---------------------------------------------------------------- značka (hvězdička)

def asterisk(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, width: float, color) -> None:
    """Šestiramenná hvězdička se zaoblenými konci; jedno rameno svisle nahoru."""
    for k in range(6):
        a = math.radians(-90 + 60 * k)
        x, y = cx + r * math.cos(a), cy + r * math.sin(a)
        d.line((cx, cy, x, y), fill=color, width=int(width))
        d.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=color)
    d.ellipse((cx - width / 2, cy - width / 2, cx + width / 2, cy + width / 2), fill=color)


def draw_mark(size: int, bg_circle: bool = False, glow: bool = True) -> Image.Image:
    """Mátová hvězdička (na tmavém kruhu pro avatar). Kreslí se 4× větší kvůli vyhlazení."""
    ss = 4
    S = size * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    if bg_circle:
        ImageDraw.Draw(img).ellipse((0, 0, S - 1, S - 1), fill=BG + (255,))
    r = S * (0.30 if bg_circle else 0.40)  # v kruhu menší, ať ho YouTube neořízne
    w = r * 0.42
    cx = cy = S / 2
    if glow:
        g = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        asterisk(ImageDraw.Draw(g), cx, cy, r, w, MINT + (120,))
        img.alpha_composite(g.filter(ImageFilter.GaussianBlur(S * 0.04)))
    asterisk(ImageDraw.Draw(img), cx, cy, r, w, MINT + (255,))
    return img.resize((size, size), Image.LANCZOS)


# ---------------------------------------------------------------- texty

def wordmark(height: int, with_mark: bool = True) -> Image.Image:
    """Logo s názvem: hvězdička + THE (bílá) ASTERISK (mátová), průhledné pozadí."""
    ss = 2
    H = height * ss
    f = head(int(H * 0.42))
    wa, wb = f.getlength(NAME_A + " "), f.getlength(NAME_B)
    mark_w = int(H * 0.8) if with_mark else 0
    gap = int(H * 0.08) if with_mark else 0
    W = int(mark_w + gap + wa + wb + H * 0.1)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if with_mark:
        img.alpha_composite(draw_mark(mark_w, glow=False), (0, (H - mark_w) // 2))
    d = ImageDraw.Draw(img)
    x, y = mark_w + gap, H / 2
    d.text((x, y), NAME_A + " ", font=f, fill=WHITE, anchor="lm")
    d.text((x + wa, y), NAME_B, font=f, fill=MINT, anchor="lm")
    return img.resize((W // ss, height), Image.LANCZOS)


# ---------------------------------------------------------------- banner

def banner() -> tuple[Image.Image, Image.Image]:
    """YouTube banner 2560×1440. Bezpečná zóna (vidět všude) = 1546×423 uprostřed."""
    W, H = 2560, 1440
    ss = 2
    S = (W * ss, H * ss)
    img = Image.new("RGBA", S, BG + (255,))

    # pozadí: řádky „drobného písma“, občas s malou hvězdičkou; uprostřed slábnou kvůli čitelnosti
    fine = Image.new("RGBA", S, (0, 0, 0, 0))
    fd = ImageDraw.Draw(fine)
    lh, step = 7 * ss, 26 * ss
    for row, y in enumerate(range(0, S[1], step)):
        x = (row * 37 % 90) * ss
        n = 0
        while x < S[0]:
            w = (60 + (row * 31 + n * 53) % 180) * ss  # „slova“ různé délky
            fd.rounded_rectangle((x, y, x + w, y + lh), radius=lh / 2, fill=LINE + (90,))
            x += w + 14 * ss
            if (row * 7 + n * 13) % 41 == 0:  # tu a tam hvězdička = háček v textu
                asterisk(fd, x + 6 * ss, y + lh / 2, 9 * ss, 4 * ss, MINT + (110,))
                x += 26 * ss
            n += 1
    fade = Image.new("L", S, 255)
    ImageDraw.Draw(fade).ellipse((S[0] * 0.12, S[1] * 0.30, S[0] * 0.88, S[1] * 0.70), fill=0)
    fade = fade.filter(ImageFilter.GaussianBlur(S[1] * 0.08))
    img.paste(fine, (0, 0), Image.composite(fine.getchannel("A"), Image.new("L", S, 0), fade))

    d = ImageDraw.Draw(img)
    safe = (507 * ss, 508 * ss, 2053 * ss, 931 * ss)
    cy = (safe[1] + safe[3]) / 2

    # hvězdička vlevo v bezpečné zóně
    mark_h = int(300 * ss)
    mark_x = safe[0] + 20 * ss
    img.alpha_composite(draw_mark(mark_h), (int(mark_x), int(cy - mark_h / 2)))

    # název a podtitulky vpravo – zmenšují se, dokud se nevejdou do bezpečné zóny (s rezervou)
    text_x = mark_x + mark_h + 40 * ss
    max_w = safe[2] - text_x - 40 * ss
    size = 190 * ss
    while True:
        f = head(size)
        wa, wb = f.getlength(NAME_A + " "), f.getlength(NAME_B)
        if wa + wb <= max_w:
            break
        size -= 2 * ss
    tag_size = 44 * ss
    while body(tag_size).getlength(TAGLINE) > max_w:
        tag_size -= ss
    ft, fs = body(tag_size), body(int(tag_size * 0.66), "Bold")
    name_y = cy - 30 * ss
    d.text((text_x, name_y), NAME_A + " ", font=f, fill=WHITE, anchor="ls")
    d.text((text_x + wa, name_y), NAME_B, font=f, fill=MINT, anchor="ls")
    tw = ft.getlength(TAGLINE)
    ty = name_y + 72 * ss
    d.text((text_x + 4 * ss, ty), TAGLINE, font=ft, fill=WHITE, anchor="ls")
    d.rectangle((text_x + 4 * ss, ty + 14 * ss, text_x + tw + 4 * ss, ty + 20 * ss), fill=MINT_DARK + (255,))
    d.text((text_x + 4 * ss, ty + 64 * ss), SUBLINE, font=fs, fill=MINT, anchor="ls")

    final = img.resize((W, H), Image.LANCZOS).convert("RGB")

    prev = final.copy().convert("RGBA")
    o = ImageDraw.Draw(prev)
    o.rectangle((0, 508, W - 1, 931), outline=(80, 200, 255), width=4)  # desktop (max)
    o.rectangle((507, 508, 2053, 931), outline=(255, 70, 70), width=5)  # bezpečná zóna (mobil)
    return final, prev.convert("RGB")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    # Profilový obrázek: YouTube ho ořízne do kruhu → hvězdička uprostřed na tmavém kruhu
    avatar = Image.new("RGBA", (800, 800), BG + (255,))
    avatar.alpha_composite(draw_mark(800, bg_circle=True))
    avatar.convert("RGB").save(OUT / "logo_800.png")
    draw_mark(1024, glow=False).save(OUT / "logo_mark_transparent.png")
    draw_mark(150, glow=False).save(OUT / "watermark_150.png")  # YouTube „Branding watermark“
    wordmark(400).save(OUT / "wordmark_transparent.png")
    wm = wordmark(400)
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
