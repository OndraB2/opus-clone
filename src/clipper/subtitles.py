"""Generování animovaných titulků ASS ze slov s časy (zvýraznění aktuálního slova)."""

from __future__ import annotations

from pathlib import Path

from clipper.config import SubtitleStyle
from clipper.transcribe import Word

W, H = 1080, 1920
BREAK_PUNCT = (".", ",", "?", "!", "…", ":", ";")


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


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def group_lines(words: list[Word], max_words: int, max_chars: int) -> list[list[Word]]:
    """Rozdělí slova do krátkých řádků: limit slov/znaků, zlom na interpunkci a pauzách."""
    lines: list[list[Word]] = []
    cur: list[Word] = []
    for i, w in enumerate(words):
        if cur:
            chars = sum(len(x.w) + 1 for x in cur) + len(w.w)
            gap = w.s - cur[-1].e
            if len(cur) >= max_words or chars > max_chars or gap > 0.5 or cur[-1].w.endswith(BREAK_PUNCT):
                lines.append(cur)
                cur = []
        cur.append(w)
    if cur:
        lines.append(cur)
    return lines


def _wrap(text: str, max_chars: int) -> str:
    lines, cur = [], ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > max_chars:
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
    max_chars = 18 if width < height else 40
    box = _ass_color("#000000", 0x40)
    return (f"Dialogue: 1,{_ts(start)},{_ts(end)},Default,,0,0,0,,"
            f"{{\\an8\\pos({width // 2},{int(height * 0.09)})\\fs{size}\\bord{style.outline + 4}"
            f"\\3c{box}\\fad(150,250)}}{_wrap(text.upper() if style.uppercase else text, max_chars)}")


def build_ass(words: list[Word], clip_start: float, clip_end: float, style: SubtitleStyle,
              width: int = W, height: int = H, extra_events: list[str] | None = None) -> str:
    """Vytvoří obsah .ass souboru; časy jsou relativní k začátku klipu."""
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

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    hl = _ass_color(style.highlight)
    events: list[str] = []
    lines = group_lines(rel, style.max_words, style.max_chars)
    for li, line in enumerate(lines):
        line_end = line[-1].e
        nxt = lines[li + 1][0].s if li + 1 < len(lines) else clip_end - clip_start
        hold_end = min(nxt, line_end + 0.4)  # krátce podržet po posledním slově
        for wi, w in enumerate(line):
            start = w.s
            end = line[wi + 1].s if wi + 1 < len(line) else hold_end
            if end <= start:
                continue
            parts = []
            for j, x in enumerate(line):
                t = _escape(x.w)
                parts.append(f"{{\\c{hl}\\fscx112\\fscy112}}{t}{{\\r}}" if j == wi else t)
            pop = "\\t(0,80,\\fscx104\\fscy104)" if wi == 0 else ""
            events.append(
                f"Dialogue: 0,{_ts(start)},{_ts(end)},Default,,0,0,0,,"
                f"{{\\an5\\pos({W // 2},{y}){pop}}}{' '.join(parts)}"
            )
    return header + "\n".join(events + (extra_events or [])) + "\n"


def write_ass(path: Path, words: list[Word], clip_start: float, clip_end: float, style: SubtitleStyle,
              **kwargs) -> Path:
    path.write_text(build_ass(words, clip_start, clip_end, style, **kwargs), encoding="utf-8")
    return path
