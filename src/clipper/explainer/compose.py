"""Složení videa: záběry → jednotný formát → spojení → titulky + hlas + hudba (ffmpeg)."""

from __future__ import annotations

import json
import logging
import random
import re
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


def loudness(path: Path) -> float | None:
    """Integrovaná hlasitost souboru v LUFS (EBU R128), None když měření selže."""
    res = subprocess.run(["ffmpeg", "-nostats", "-hide_banner", "-i", str(path), "-af", "ebur128",
                          "-f", "null", "-"], capture_output=True, text=True)
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", res.stderr)
    return float(found[-1]) if found and float(found[-1]) > -69 else None  # -70 = ticho


def _music_loudness(track: Path) -> float | None:
    """Hlasitost skladby s cache v data/ (měří se jen jednou, klíč = jméno + velikost + čas změny)."""
    from clipper.config import get_settings

    cache_file = get_settings().data_dir / "music_loudness.json"
    try:
        cache = json.loads(cache_file.read_text())
    except (OSError, ValueError):
        cache = {}
    st = track.stat()
    key = f"{track.name}|{st.st_size}|{int(st.st_mtime)}"
    if key not in cache:
        cache[key] = loudness(track)
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
    return cache[key]


def music_gain_db(music: Path, voice: Path, gap_db: float) -> float:
    """Zesílení hudby (dB), aby hrála přesně gap_db pod hlasem – nezávisle na tom, jak je nahraná."""
    vi, mi = loudness(voice), _music_loudness(music)
    if vi is None or mi is None:
        log.warning("Hlasitost hlasu/hudby nezměřena → hudba −24 dB")
        return -24.0
    gain = max(-45.0, min(6.0, (vi - gap_db) - mi))
    log.info("Hudba %s: %.1f LUFS, hlas %.1f LUFS → %+.1f dB (odstup %.0f dB)", music.name, mi, vi, gain, gap_db)
    return gain


def _audio(vi: int, voice: Path, music: Path | None, gap_db: float) -> tuple[list[str], str]:
    """Vstupy a filtr pro zvuk: hlas (vstup č. vi) + hudba o gap_db pod ním, výstup [a]."""
    inputs = ["-i", str(voice.resolve())]
    if not music:
        return inputs, f"[{vi}:a]aresample=48000,loudnorm=I=-14:TP=-1.5:LRA=11[a]"
    inputs += ["-stream_loop", "-1", "-i", str(music.resolve())]
    gain = music_gain_db(music, voice, gap_db)
    # amix ztlumí oba vstupy stejně → poměr hlas/hudba zůstane, celkovou úroveň srovná loudnorm
    return inputs, (f"[{vi}:a]aresample=48000[vo];[{vi + 1}:a]aresample=48000,volume={gain:.2f}dB[mu];"
                    f"[vo][mu]amix=inputs=2:duration=first:dropout_transition=0,"
                    f"loudnorm=I=-14:TP=-1.5:LRA=11[a]")


def remix_audio(video: Path, voice: Path, music: Path | None, music_gap_db: float) -> Path:
    """Znovu smíchá zvuk hotového videa z uloženého hlasu a hudby; obraz se jen zkopíruje."""
    tmp = video.with_suffix(".remix.mp4")
    inputs, audio = _audio(1, voice, music, music_gap_db)
    _run(["ffmpeg", "-y", "-v", "error", "-i", str(video.resolve()), *inputs, "-filter_complex", audio,
          "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
          "-shortest", "-movflags", "+faststart", str(tmp.resolve())])
    tmp.replace(video)
    return video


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
            width: int, height: int, music: Path | None, music_gap_db: float,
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
        audio_in, audio = _audio(vi, voice, music, music_gap_db)
        inputs += audio_in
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
