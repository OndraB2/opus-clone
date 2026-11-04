"""Složení videa: záběry → jednotný formát → spojení → titulky + hlas + hudba (ffmpeg)."""

from __future__ import annotations

import logging
import random
import shutil
import subprocess
from pathlib import Path

from clipper.explainer.broll import Shot

log = logging.getLogger(__name__)

FPS = 30
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac"}
# Výstup explicitně progresivní + BT.709: s "neznámým" pořadím půlsnímků některé přehrávače
# (VLC, GStreamer) zapnou deinterlace a slévají sousední snímky → na střihu titulků „dvojitý“ text.
VIDEO_FLAGS = ["-field_order", "progressive", "-color_range", "tv", "-colorspace", "bt709",
               "-color_primaries", "bt709", "-color_trc", "bt709"]


def _run(cmd: list[str], cwd: Path | None = None) -> None:
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg selhal: {res.stderr[-1500:]}")


def pick_music(music_dir: Path | None, seed: int) -> Path | None:
    if not music_dir or not music_dir.exists():
        return None
    tracks = sorted(p for p in music_dir.iterdir() if p.suffix.lower() in AUDIO_EXTS)
    return random.Random(seed).choice(tracks) if tracks else None


def _segment(shot: Shot, frames: int, width: int, height: int, out: Path) -> None:
    dur = frames / FPS
    vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
          f"setsar=1,fps={FPS}")
    if shot.path is None:
        inp = ["-f", "lavfi", "-i", f"color=c=0x15171c:s={width}x{height}:r={FPS}"]
        vf = "setsar=1"
    else:
        inp = (["-stream_loop", "-1"] if shot.loop else []) + ["-ss", f"{shot.offset:.3f}", "-i", str(shot.path)]
    _run(["ffmpeg", "-y", "-v", "error", *inp, "-frames:v", str(frames), "-t", f"{dur:.3f}", "-vf", vf,
          "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(out)])


def compose(shots: list[tuple[Shot, float, float]], voice: Path, ass: Path, out: Path,
            width: int, height: int, music: Path | None, music_volume: float,
            bottom: Shot | None = None) -> Path:
    """shots: [(záběr, start, end)] v sekundách hlasu, souvisle od 0 do konce hlasu.

    bottom: split-screen – záběry vyplní horní polovinu, `bottom` (souvislý gameplay) dolní.
    """
    work = out.parent / f".work_{out.stem}"
    work.mkdir(parents=True, exist_ok=True)
    top_h = height // 2 if bottom else height
    try:
        segs = []
        for i, (shot, start, end) in enumerate(shots):
            frames = round(end * FPS) - round(start * FPS)  # zaokrouhlení na snímky bez driftu
            if frames <= 0:
                continue
            seg = work / f"seg_{i:03d}.mp4"
            _segment(shot, frames, width, top_h, seg)
            segs.append(seg)
        if bottom:
            _segment(bottom, round(shots[-1][2] * FPS), width, height - top_h, work / "bottom.mp4")
        (work / "list.txt").write_text("".join(f"file '{s.name}'\n" for s in segs))
        _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "list.txt",
              "-c", "copy", "video.mp4"], cwd=work)

        shutil.copy(ass, work / "subs.ass")
        total = shots[-1][2]
        inputs = ["-i", "video.mp4"]
        if bottom:
            inputs += ["-i", "bottom.mp4"]
            video = "[0:v][1:v]vstack=inputs=2[stk];[stk]ass=subs.ass[v]"
        else:
            video = "[0:v]ass=subs.ass[v]"
        vi = 2 if bottom else 1  # index vstupu s hlasem
        inputs += ["-i", str(voice.resolve())]
        if music:
            inputs += ["-stream_loop", "-1", "-i", str(music.resolve())]
            audio = (f"[{vi}:a]aresample=48000[vo];[{vi + 1}:a]aresample=48000,volume={music_volume}[mu];"
                     f"[vo][mu]amix=inputs=2:duration=first:dropout_transition=0,"
                     f"loudnorm=I=-14:TP=-1.5:LRA=11[a]")
        else:
            audio = f"[{vi}:a]aresample=48000,loudnorm=I=-14:TP=-1.5:LRA=11[a]"
        _run(["ffmpeg", "-y", "-v", "error", *inputs,
              "-filter_complex", f"{video};{audio}",
              "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}",
              "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", *VIDEO_FLAGS,
              "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart",
              str(out.resolve())], cwd=work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log.info("Složeno %s (%.1f s, %d záběrů)", out.name, shots[-1][2], len(shots))
    return out
