"""Výroba jednoho videa ze scénáře: hlas → časování → záběry → titulky → render."""

from __future__ import annotations

import logging
import random
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from clipper.config import ClientConfig, SubtitleStyle
from clipper.download import probe
from clipper.explainer.broll import BrollPicker, Shot
from clipper.explainer.compose import compose, pick_music, pick_sfx
from clipper.explainer.timing import align_lines, narration_words
from clipper.explainer.tts import synthesize, voices_for
from clipper.subtitles import norm_token, title_event, write_ass

log = logging.getLogger(__name__)

MAX_SHOT = 4.5  # delší věta se rozdělí na více záběrů → dynamičtější obraz


@dataclass
class Produced:
    file: Path
    duration: float
    voice: str
    credits: list[str]
    line_times: list[tuple[float, float]]
    gameplay_credits: list[str] = field(default_factory=list)
    gameplay_segment: dict | None = None  # {"file", "start"} – pro přerenderování stejným úsekem
    clean_frame: dict | None = None  # {"path", "at"} – záběr bez titulků (cover pro Instagram)
    music: str | None = None  # použitá skladba (pro pozdější přemíchání zvuku)
    sfx: list = field(default_factory=list)  # [[čas, soubor]] zvukové efekty (pro přemíchání)


STOPWORDS = {"the", "and", "for", "that", "this", "with", "you", "your", "are", "was", "but", "not", "they",
             "have", "from", "his", "her", "its", "our", "their", "what", "when", "who", "how", "why"}


def keyword_tokens(lines: list[str], emphasis: list[list[str]] | None) -> set[str]:
    """Slova k barevnému zvýraznění: od Claude (emphasis), jinak čísla ve větě."""
    out: set[str] = set()
    for i, text in enumerate(lines):
        marked = (emphasis[i] if emphasis and i < len(emphasis) else None) or [
            w for w in text.split() if any(ch.isdigit() for ch in w)]
        for phrase in marked:
            out |= {t for t in (norm_token(w) for w in phrase.split())
                    if t and t not in STOPWORDS and (len(t) > 2 or t.isdigit())}
    return out


def _cut_times(shots: list[tuple[Shot, float, float]]) -> list[float]:
    """Časy skutečných střihů (navazující kus stejného gameplaye střih není)."""
    cuts = []
    for (a, _, a_end), (b, b_start, _) in zip(shots, shots[1:]):
        continuous = (a.path is not None and a.path == b.path and abs(a.offset + a.duration - b.offset) < 0.1)
        if not continuous:
            cuts.append(b_start)
    return cuts


def plan_sfx(ex, shots, words, keywords: set[str], seed: int, title: bool,
             graphics_at: list[float] | None = None) -> list[tuple[float, Path]]:
    """Úder na začátku, „whoosh“ na střizích (max. jednou za 2 s) a při objevení infografiky,
    „pop“ na klíčových slovech."""
    rng = random.Random(seed)
    events: list[tuple[float, Path]] = []
    hit = pick_sfx(ex.sfx_dir, "hit", rng) if title else None
    if hit:
        events.append((0.0, hit))
    last = 0.0
    whooshes = list(graphics_at or [])
    for t in whooshes:
        f = pick_sfx(ex.sfx_dir, "whoosh", rng)
        if f:
            events.append((max(0.0, t - 0.1), f))
    for t in _cut_times(shots):
        if any(abs(t - g) < 1.0 for g in graphics_at or []):
            continue
        if t - last >= 2.0 and t > 1.0:
            f = pick_sfx(ex.sfx_dir, "whoosh", rng)
            if f:
                events.append((max(0.0, t - 0.15), f))  # vrchol zvuku těsně před střihem
                whooshes.append(t)
            last = t
    last_pop = -9.0
    for w in words:
        if norm_token(w.w) in keywords and w.s - last_pop >= 1.5 and all(abs(w.s - t) > 0.4 for t in whooshes):
            f = pick_sfx(ex.sfx_dir, "pop", rng)
            if f:
                events.append((w.s, f))
            last_pop = w.s
    return sorted(events, key=lambda e: e[0])


def _plan_shots(picker: BrollPicker, broll: list[list[str]], times: list[tuple[float, float]],
                allow_gameplay: bool = True) -> list[tuple[Shot, float, float]]:
    out = []
    for kws, (start, end) in zip(broll, times):
        span = end - start
        n = max(1, round(span / MAX_SHOT))
        step = span / n
        for k in range(n):
            s, e = start + k * step, start + (k + 1) * step
            rotated = kws[k % len(kws):] + kws[:k % len(kws)] if kws else []
            out.append((picker.shot(rotated, e - s, allow_gameplay=allow_gameplay), s, e))
    return picker.finalize(out)  # gameplay záběry z jednoho úseku přesně potřebné délky


def _speed_up(voice: Path, total: float, max_seconds: float) -> float:
    """Short delší než limit: zrychlit hlas (atempo zachová výšku), nejvýš o 20 %."""
    import subprocess

    tempo = min(1.2, total / (max_seconds - 0.3))
    tmp = voice.with_suffix(".fast.mp3")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(voice), "-filter:a", f"atempo={tempo:.3f}",
                    "-b:a", "160k", str(tmp)], check=True)
    tmp.replace(voice)
    new = probe(voice)["duration"]
    log.info("Hlas %.1f s > %.0f s → zrychleno %.2f× na %.1f s", total, max_seconds, tempo, new)
    if new > max_seconds + 0.5:
        log.warning("Short má i po zrychlení %.1f s – scénář je moc dlouhý", new)
    return new


def produce(lines: list[str], broll: list[list[str]], cfg: ClientConfig, out: Path, *,
            landscape: bool = False, title: str | None = None, seed: int = 0,
            gameplay_hint: dict | None = None, background: str | None = None,
            emphasis: list[list[str]] | None = None, graphics: list[dict | None] | None = None) -> Produced:
    """lines: věty k namluvení; broll: klíčová slova pro každou větu (stejná délka).

    background: přepíše explainer.background (varianta experimentu).
    emphasis: klíčová slova každé věty k barevnému zvýraznění (jinak se zvýrazní čísla).
    graphics: infografika ke každé větě (scripts.Graphic jako dict) nebo None.
    """
    ex = cfg.explainer
    if background:
        ex = ex.model_copy(update={"background": background})
    out.parent.mkdir(parents=True, exist_ok=True)
    width, height = (1920, 1080) if landscape else (1080, 1920)

    voice_name = voices_for(ex.tts_provider, ex.voices)[seed % len(voices_for(ex.tts_provider, ex.voices))]
    voice = synthesize(" ".join(lines), ex.tts_provider, voice_name, ex.voice_instructions,
                       out.with_suffix(".voice.mp3"))
    total = probe(voice)["duration"]
    if not landscape and total > ex.max_seconds:
        total = _speed_up(voice, total, ex.max_seconds)
    words = narration_words(voice)
    times = align_lines(lines, words, total)

    picker = BrollPicker(ex, "landscape" if landscape else "portrait", seed=seed, total=total,
                         gameplay_hint=gameplay_hint)
    layout = "split" if ex.layout == "split" and not landscape else "full"
    if layout == "split" and not picker.gameplay:
        log.warning("layout: split potřebuje gameplay v %s → celá obrazovka", ex.gameplay_dir)
        layout = "full"
    bottom = None
    if layout == "split":
        # nahoře záběry k větám (bez gameplaye), dole jeden souvislý kus gameplaye
        shots = _plan_shots(picker, broll, times, allow_gameplay=False)
        bottom = picker.gameplay_track(total).take(total)
    elif ex.background == "gameplay" and picker.gameplay:
        shots = [(picker.gameplay_track(total).take(total), 0.0, total)]  # souvislý gameplay, žádné skoky
    else:
        shots = _plan_shots(picker, broll, times)  # mix: gameplay úseky na sebe navazují

    style = cfg.subtitles
    if layout == "split":  # titulky na švu mezi polovinami
        style = SubtitleStyle(**{**style.model_dump(), "position_y": 0.5})
    if landscape:
        style = SubtitleStyle(**{**style.model_dump(), "size": 62, "position_y": 0.86,
                                 "max_words": 6, "max_chars": 42, "uppercase": False})
    extra = [title_event(title, 0.0, min(2.8, times[0][1] + 0.5), style, width, height)] if title else []
    keywords = keyword_tokens(lines, emphasis)
    ass = write_ass(out.with_suffix(".ass"), words, 0.0, total, style,
                    width=width, height=height, extra_events=extra, keywords=keywords)
    music = pick_music(ex.music_dir, seed)
    gfx_dir = out.parent / f".gfx_{out.stem}"
    overlays = _render_graphics(cfg, graphics, times, total, width, height, style.highlight, gfx_dir,
                                skip_first=bool(title))
    # efekty jen u shortů – v 9minutovém videu by „whoosh“ každé 4 s obtěžoval
    sfx = [] if landscape else plan_sfx(ex, shots, words, keywords, seed, bool(title), [o[1] for o in overlays])
    try:
        compose(shots, voice, ass, out, width, height, music, ex.music_gap_db, bottom=bottom,
                motion=ex.motion, grade=ex.grade, fonts_dir=style.fonts_dir, sfx=sfx, sfx_gap_db=ex.sfx_gap_db,
                progress_color=(style.highlight if ex.progress_bar and not landscape else None),
                overlays=overlays)
    finally:
        shutil.rmtree(gfx_dir, ignore_errors=True)
    return Produced(out, total, voice_name, picker.credits, times, picker.gameplay_credits,
                    picker.gameplay_segment, _clean_frame(shots), str(music) if music else None,
                    [[round(t, 3), str(p)] for t, p in sfx])


def _render_graphics(cfg, graphics, times, total, width, height, color, gfx_dir: Path,
                     skip_first: bool) -> list[tuple[Path, float, float]]:
    """Infografiky k větám: zobrazí se po dobu věty (2,2–5 s), nikdy přes úvodní nadpis."""
    from clipper.explainer.graphics import render
    from clipper.explainer.scripts import Graphic

    out = []
    for i, g in enumerate(graphics or []):
        if not g or i >= len(times) or (skip_first and i == 0):
            continue
        start = times[i][0] + 0.15
        end = min(total - 0.2, max(start + 2.2, min(times[i][1], start + 5.0)))
        if end - start < 1.5 or (out and start < out[-1][2] + 0.5):
            continue
        try:
            pattern = render(cfg, Graphic.model_validate(g), width, height, color, gfx_dir / f"g{i}")
        except Exception:  # noqa: BLE001 – bez grafiky video vznikne i tak
            log.exception("Infografika u věty %d selhala", i)
            continue
        if pattern:
            out.append((pattern, start, end))
    return out


def _clean_frame(shots: list[tuple[Shot, float, float]]) -> dict | None:
    """První záběr k tématu (stock má přednost před gameplayem) – pozadí pro cover bez titulků."""
    real = [sh for sh, _, _ in shots if sh.path and sh.path.exists()]
    pick = next((sh for sh in real if not sh.pending and sh.credit), real[0] if real else None)
    if not pick:
        return None
    return {"path": str(pick.path), "at": round(pick.offset + min(1.0, pick.duration / 2), 2)}
