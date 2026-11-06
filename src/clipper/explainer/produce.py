"""Výroba jednoho videa ze scénáře: hlas → časování → záběry → titulky → render."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from clipper.config import ClientConfig, SubtitleStyle
from clipper.download import probe
from clipper.explainer.broll import BrollPicker, Shot
from clipper.explainer.compose import compose, pick_music
from clipper.explainer.timing import align_lines, narration_words
from clipper.explainer.tts import synthesize, voices_for
from clipper.subtitles import title_event, write_ass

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
            gameplay_hint: dict | None = None, background: str | None = None) -> Produced:
    """lines: věty k namluvení; broll: klíčová slova pro každou větu (stejná délka).

    background: přepíše explainer.background (varianta experimentu).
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
    ass = write_ass(out.with_suffix(".ass"), words, 0.0, total, style,
                    width=width, height=height, extra_events=extra)
    music = pick_music(ex.music_dir, seed)
    compose(shots, voice, ass, out, width, height, music, ex.music_gap_db, bottom=bottom)
    return Produced(out, total, voice_name, picker.credits, times, picker.gameplay_credits,
                    picker.gameplay_segment, _clean_frame(shots), str(music) if music else None)


def _clean_frame(shots: list[tuple[Shot, float, float]]) -> dict | None:
    """První záběr k tématu (stock má přednost před gameplayem) – pozadí pro cover bez titulků."""
    real = [sh for sh, _, _ in shots if sh.path and sh.path.exists()]
    pick = next((sh for sh in real if not sh.pending and sh.credit), real[0] if real else None)
    if not pick:
        return None
    return {"path": str(pick.path), "at": round(pick.offset + min(1.0, pick.duration / 2), 2)}
