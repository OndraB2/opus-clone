"""Finální render klipu jedním průchodem ffmpeg: 9:16 + titulky + logo + normalizace hlasitosti."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from clipper.config import ClientConfig
from clipper.reframe import Layout, analyze
from clipper.subtitles import write_ass
from clipper.transcribe import Word

log = logging.getLogger(__name__)

OUT_W, OUT_H = 1080, 1920
# Výstup explicitně progresivní + BT.709: s "neznámým" pořadím půlsnímků některé přehrávače
# (VLC, GStreamer) zapnou deinterlace a slévají sousední snímky → na střihu titulků „dvojitý“ text.
VIDEO_FLAGS = ["-field_order", "progressive", "-color_range", "tv", "-colorspace", "bt709",
               "-color_primaries", "bt709", "-color_trc", "bt709"]


def _video_filter(layout: Layout) -> str:
    if layout.mode == "crop":
        return (f"[0:v]crop=w={layout.crop_w}:h={layout.src_h}:x='{layout.crop_x_expr()}':y=0,"
                f"scale={OUT_W}:{OUT_H},setsar=1[base]")
    if layout.mode == "fit":
        return (f"[0:v]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease,"
                f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1[base]")
    # blur: celé video na šířku uprostřed, rozmazaná zvětšená kopie jako pozadí
    return (f"[0:v]split[a][b];"
            f"[a]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H},"
            f"boxblur=luma_radius=30:luma_power=2,eq=brightness=-0.08[bg];"
            f"[b]scale={OUT_W}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[base]")


def render_clip(src: Path, src_offset: float, clip_start: float, clip_end: float,
                words: list[Word], cfg: ClientConfig, out_path: Path) -> Path:
    """src začíná v čase src_offset původního videa; klip je [clip_start, clip_end]."""
    work = out_path.parent
    work.mkdir(parents=True, exist_ok=True)
    seek = clip_start - src_offset
    dur = clip_end - clip_start

    layout = analyze(src, seek, dur)
    ass = write_ass(work / f"{out_path.stem}.ass", words, clip_start, clip_end, cfg.subtitles)

    fdir = f":fontsdir={cfg.subtitles.fonts_dir}" if cfg.subtitles.fonts_dir else ""
    graph = [_video_filter(layout), f"[base]ass={ass.name}{fdir}[subs]"]
    inputs = ["-ss", f"{seek:.3f}", "-t", f"{dur:.3f}", "-i", str(src.resolve())]
    last = "[subs]"
    if cfg.logo and Path(cfg.logo).exists():
        inputs += ["-i", str(Path(cfg.logo).resolve())]
        graph.append("[1:v]scale=180:-1[logo];[subs][logo]overlay=W-w-50:80[out]")
        last = "[out]"

    cmd = [
        "ffmpeg", "-y", "-v", "error", *inputs,
        "-filter_complex", ";".join(graph),
        "-map", last, "-map", "0:a:0?",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", *VIDEO_FLAGS,
        "-r", "30", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        "-movflags", "+faststart", str(out_path.resolve()),
    ]
    log.info("Render %s (%.1f s, režim %s)", out_path.name, dur, layout.mode)
    # cwd = pracovní složka, aby cesta k .ass nepotřebovala escapování pro ffmpeg filtr
    res = subprocess.run(cmd, cwd=work, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg selhal: {res.stderr[-2000:]}")
    return out_path
