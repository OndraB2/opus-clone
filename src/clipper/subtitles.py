"""Generování animovaných titulků ASS ze slov s časy (zvýraznění aktuálního slova)."""

from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from clipper.config import SubtitleStyle
from clipper.transcribe import Word, monotonic

log = logging.getLogger(__name__)

W, H = 1080, 1920
BREAK_PUNCT = (".", ",", "?", "!", "…", ":", ";")
HIGHLIGHT_SCALE = 1.12  # zvýrazněné slovo je o 12 % větší
TITLE_PAD = 22  # okraj barevného pruhu kolem úvodního nadpisu (px)
UPCOMING_ALPHA = 0x80  # průhlednost slov, která ještě nezazněla (0 = plná, FF = neviditelná)
SIDE_MARGIN = 70  # px volného místa po stranách


@lru_cache
def _font(name: str, bold: bool, fonts_dir: str | None):
    """Najde soubor fontu (fontsdir z konfigurace, jinak fontconfig) a načte ho přes Pillow."""
    from PIL import ImageFont

    path = None
    if fonts_dir:
        cands = sorted(Path(fonts_dir).glob("*.[ot]tf"))
        key = name.lower().replace(" ", "")
        match = [c for c in cands if key in c.stem.lower().replace("-", "").replace(" ", "")]
        if bold:
            match = [c for c in match if "bold" in c.stem.lower()] or match
        path = str(match[0]) if match else None
    if not path:
        try:
            path = subprocess.run(["fc-match", "-f", "%{file}", f"{name}:{'bold' if bold else 'regular'}"],
                                  capture_output=True, text=True, timeout=10).stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            path = None
    if not path:
        log.warning("Font '%s' nenalezen, šířka titulků se jen odhaduje", name)
        return None
    return ImageFont.truetype(path, 100)


def text_width(text: str, style: SubtitleStyle, size: int | None = None) -> float:
    """Šířka textu v px tak, jak ho vykreslí libass (velikost fontu v ASS = výška řádku)."""
    size = size or style.size
    f = _font(style.font, style.bold, str(style.fonts_dir) if style.fonts_dir else None)
    if f is None:
        return len(text) * size * 0.62 + 2 * style.outline
    ascent, descent = f.getmetrics()
    return f.getlength(text) * size / (ascent + descent) + 2 * style.outline


def line_width(words: list[str], style: SubtitleStyle) -> float:
    """Šířka řádku včetně rezervy na zvětšené zvýrazněné slovo."""
    if not words:
        return 0.0
    widest = max(text_width(w, style) for w in words)
    return text_width(" ".join(words), style) + widest * (HIGHLIGHT_SCALE - 1)


def _ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _ts(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def norm_token(word: str) -> str:
    """Slovo bez interpunkce a symbolů, malými písmeny („$20,“ → „20“) – pro párování klíčových slov."""
    return re.sub(r"[^0-9a-z\u00c0-\u024f]", "", word.lower())


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def group_lines(words: list[Word], max_words: int, max_chars: int,
                fits: Callable[[list[str]], bool] | None = None) -> list[list[Word]]:
    """Rozdělí slova do krátkých řádků: limit slov/znaků/šířky, zlom na interpunkci a pauzách."""
    lines: list[list[Word]] = []
    cur: list[Word] = []
    for i, w in enumerate(words):
        if cur:
            chars = sum(len(x.w) + 1 for x in cur) + len(w.w)
            gap = w.s - cur[-1].e
            too_wide = fits is not None and not fits([x.w for x in cur] + [w.w])
            if (len(cur) >= max_words or chars > max_chars or too_wide or gap > 0.5
                    or cur[-1].w.endswith(BREAK_PUNCT)):
                lines.append(cur)
                cur = []
        cur.append(w)
    if cur:
        lines.append(cur)
    return lines


def _wrap(text: str, fits: Callable[[str], bool]) -> str:
    lines, cur = [], ""
    for word in text.split():
        if cur and not fits(f"{cur} {word}"):
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    if cur:
        lines.append(cur)
    return "\\N".join(_escape(x) for x in lines)


def title_event(text: str, start: float, end: float, style: SubtitleStyle,
                width: int = W, height: int = H) -> str:
    """Velký titulek (hook) nahoře na obrazovce, se zvýrazněným podkladem."""
    size = int(style.size * 0.85)
    avail = (width if width < height else width * 0.7) - 2 * SIDE_MARGIN
    text = text.upper() if style.uppercase else text
    if style.title_box:  # pruh v barvě kanálu (styl Title, BorderStyle 3), krátce „naskočí“
        pad = TITLE_PAD
        wrapped = _wrap(text, lambda t: text_width(t, style, size) + 2 * pad <= avail)
        return (f"Dialogue: 1,{_ts(start)},{_ts(end)},Title,,0,0,0,,"
                f"{{\\an8\\pos({width // 2},{int(height * 0.09)})\\fs{size}"
                f"\\fscx86\\fscy86\\t(0,160,\\fscx104\\fscy104)\\t(160,260,\\fscx100\\fscy100)"
                f"\\fad(80,250)}}{wrapped}")
    box = _ass_color("#000000", 0x40)
    return (f"Dialogue: 1,{_ts(start)},{_ts(end)},Default,,0,0,0,,"
            f"{{\\an8\\pos({width // 2},{int(height * 0.09)})\\fs{size}\\bord{style.outline + 4}"
            f"\\3c{box}\\fad(150,250)}}{_wrap(text, lambda t: text_width(t, style, size) <= avail)}")


def build_ass(words: list[Word], clip_start: float, clip_end: float, style: SubtitleStyle,
              width: int = W, height: int = H, extra_events: list[str] | None = None,
              keywords: set[str] | None = None) -> str:
    """Vytvoří obsah .ass souboru; časy jsou relativní k začátku klipu.

    keywords: None = barvou se zvýrazní právě vyslovené slovo (klasické karaoke).
    Množina (norm_token) = barvu mají jen klíčová slova; slova, která ještě nezazněla, jsou
    poloprůhledná (šířka řádku se nemění, takže text neposkakuje).
    """
    W, H = width, height  # noqa: N806 – lokální přepsání rozměrů plátna
    rel = [Word(w=w.w.upper() if style.uppercase else w.w,
                s=max(0.0, w.s - clip_start), e=min(clip_end, w.e) - clip_start)
           for w in words if w.e > clip_start and w.s < clip_end]
    y = int(H * style.position_y)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{style.font},{style.size},{_ass_color(style.color)},{_ass_color(style.highlight)},{_ass_color(style.outline_color)},{_ass_color("#000000", 0x60)},{-1 if style.bold else 0},0,0,0,100,100,0,0,1,{style.outline},{style.shadow},5,60,60,0,1
Style: Title,{style.font},{style.size},{_ass_color("#111111")},{_ass_color("#111111")},{_ass_color(style.highlight)},{_ass_color("#000000", 0x80)},{-1 if style.bold else 0},0,0,0,100,100,0,0,3,{TITLE_PAD},0,8,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    hl = _ass_color(style.highlight)
    rel = monotonic(rel)
    timed: list[tuple[float, float, str]] = []
    avail = W - 2 * SIDE_MARGIN
    lines = group_lines(rel, style.max_words, style.max_chars,
                        fits=lambda ws: line_width(ws, style) <= avail)
    for li, line in enumerate(lines):
        line_end = line[-1].e
        nxt = lines[li + 1][0].s if li + 1 < len(lines) else clip_end - clip_start
        hold_end = min(nxt, line_end + 0.4)  # krátce podržet po posledním slově
        # Nevejde se ani samotné (dlouhé) slovo → celý řádek zmenšit, ať nepřeteče přes okraj
        k = min(1.0, int(avail / max(1.0, line_width([x.w for x in line], style)) * 100) / 100)  # dolů
        base = f"\\fscx{k * 100:.0f}\\fscy{k * 100:.0f}" if k < 1.0 else ""
        hl_scale = f"{k * HIGHLIGHT_SCALE * 100:.0f}"
        for wi, w in enumerate(line):
            start = w.s
            end = line[wi + 1].s if wi + 1 < len(line) else hold_end
            if end <= start:
                continue
            parts = []
            for j, x in enumerate(line):
                t = _escape(x.w)
                if keywords is None:
                    parts.append(f"{{\\c{hl}\\fscx{hl_scale}\\fscy{hl_scale}}}{t}{{\\r{base}}}" if j == wi else t)
                    continue
                # Šířka řádku se nesmí měnit (jinak řádek zarovnaný na střed při každém slově poskočí):
                # slova, která ještě nezazněla, jsou poloprůhledná, vyslovené se „rozsvítí“.
                color = f"\\c{hl}" if norm_token(x.w) in keywords else ""
                dim = f"\\1a&H{UPCOMING_ALPHA:02X}&\\3a&H{UPCOMING_ALPHA:02X}&\\4a&HFF&" if j > wi else ""
                tags = color + dim
                parts.append(f"{{{tags}}}{t}{{\\r{base}}}" if tags else t)
            # nový řádek krátce naskočí z 96 % na plnou velikost a na ní zůstane (žádný skok u dalšího slova)
            full = f"\\fscx{k * 100:.0f}\\fscy{k * 100:.0f}"
            pop = f"\\fscx{k * 96:.0f}\\fscy{k * 96:.0f}\\t(0,90,{full})" if wi == 0 else ""
            timed.append((start, end, f"{{\\an5\\pos({W // 2},{y}){base}{pop}}}{' '.join(parts)}"))
    # Pojistka: titulek musí zmizet nejpozději ve chvíli, kdy začíná další (žádné překryvy).
    timed.sort(key=lambda x: x[0])
    events = []
    for i, (start, end, text) in enumerate(timed):
        if i + 1 < len(timed):
            end = min(end, timed[i + 1][0])
        if end - start >= 0.01:
            events.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Default,,0,0,0,,{text}")
    return header + "\n".join(events + (extra_events or [])) + "\n"


def write_ass(path: Path, words: list[Word], clip_start: float, clip_end: float, style: SubtitleStyle,
              **kwargs) -> Path:
    path.write_text(build_ass(words, clip_start, clip_end, style, **kwargs), encoding="utf-8")
    return path
