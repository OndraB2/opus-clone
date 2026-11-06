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
    """Hlasitost skladby/efektu s cache v data/ (měří se jednou, klíč = jméno + velikost + čas změny)."""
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


def _audio(vi: int, voice: Path, music: Path | None, gap_db: float,
           sfx_track: Path | None = None) -> tuple[list[str], str]:
    """Vstupy a filtr pro zvuk: hlas (vstup č. vi) + hudba o gap_db pod ním (+ stopa efektů), výstup [a]."""
    inputs = ["-i", str(voice.resolve())]
    chains, labels = [f"[{vi}:a]aresample=48000[vo]"], ["[vo]"]
    nxt = vi + 1
    if music:
        inputs += ["-stream_loop", "-1", "-i", str(music.resolve())]
        gain = music_gain_db(music, voice, gap_db)
        chains.append(f"[{nxt}:a]aresample=48000,volume={gain:.2f}dB[mu]")
        labels.append("[mu]")
        nxt += 1
    if sfx_track:
        inputs += ["-i", str(sfx_track.resolve())]
        chains.append(f"[{nxt}:a]aresample=48000[fx]")
        labels.append("[fx]")
    if len(labels) == 1:
        return inputs, f"[{vi}:a]aresample=48000,loudnorm=I=-14:TP=-1.5:LRA=11[a]"
    # amix ztlumí všechny vstupy stejně → poměry zůstanou, celkovou úroveň srovná loudnorm
    return inputs, (";".join(chains) + f";{''.join(labels)}amix=inputs={len(labels)}:duration=first:"
                    f"dropout_transition=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]")


def sfx_track(events: list[tuple[float, Path]], voice: Path, gap_db: float, total: float, out: Path) -> Path | None:
    """Stopa zvukových efektů: každý efekt v daném čase, gap_db pod hlasem (hlasitost se měří)."""
    events = [(t, p) for t, p in events if 0 <= t < total]
    if not events:
        return None
    vi = loudness(voice)
    inputs, chains = [], []
    for i, (t, path) in enumerate(events):
        li = _music_loudness(path)
        gain = max(-40.0, min(6.0, (vi - gap_db) - li)) if vi is not None and li is not None else -18.0
        ms = int(t * 1000)
        inputs += ["-i", str(path.resolve())]
        chains.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,volume={gain:.2f}dB,"
                      f"adelay={ms}|{ms}[s{i}]")
    n = len(events)
    mix = "".join(f"[s{i}]" for i in range(n))
    graph = ";".join(chains) + (f";{mix}amix=inputs={n}:duration=longest:dropout_transition=0,volume={n},"
                                f"apad[out]" if n > 1 else f";{mix}apad[out]")
    _run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[out]",
          "-t", f"{total:.3f}", "-ar", "48000", str(out)])
    return out


def pick_sfx(sfx_dir: Path | None, kind: str, rng: random.Random) -> Path | None:
    d = sfx_dir / kind if sfx_dir else None
    if not d or not d.is_dir():
        return None
    files = sorted(p for p in d.iterdir() if p.suffix.lower() in AUDIO_EXTS)
    return rng.choice(files) if files else None


# Barevné ladění kanálu (celé video stejně → náhodné stock záběry působí jako jeden celek)
GRADES = {
    "none": "",
    "warm": "eq=contrast=1.05:saturation=0.82,colorbalance=rs=0.05:bs=-0.06:rm=0.04:bm=-0.05,vignette=PI/5",
    "punchy": "eq=contrast=1.08:saturation=1.15,vignette=PI/6",
}
OVERSCAN = 1.12  # pro pohyb kamery: záběr o 12 % větší, výřez po něm pomalu jede
STILL_OVERSCAN = 1.18  # u fotek výraznější pohyb (statický obraz by jinak působil mrtvě)
PANS = [(0, 0.5, 1, 0.5), (1, 0.5, 0, 0.5), (0.5, 1, 0.5, 0), (0.5, 0, 0.5, 1), (0, 1, 1, 0), (1, 0, 0, 1)]


def remix_audio(video: Path, voice: Path, music: Path | None, music_gap_db: float,
                sfx: list[tuple[float, Path]] | None = None, sfx_gap_db: float = 12.0) -> Path:
    """Znovu smíchá zvuk hotového videa z uloženého hlasu, hudby a efektů; obraz se jen zkopíruje."""
    tmp = video.with_suffix(".remix.mp4")
    fx = None
    if sfx:
        from clipper.download import probe
        fx = sfx_track(sfx, voice, sfx_gap_db, probe(voice)["duration"], video.with_suffix(".sfx.wav"))
    inputs, audio = _audio(1, voice, music, music_gap_db, fx)
    _run(["ffmpeg", "-y", "-v", "error", "-i", str(video.resolve()), *inputs, "-filter_complex", audio,
          "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
          "-shortest", "-movflags", "+faststart", str(tmp.resolve())])
    tmp.replace(video)
    if fx:
        fx.unlink(missing_ok=True)
    return video


def _still(shot: Shot, frames: int, width: int, height: int, out: Path, pan: int | None) -> None:
    """Fotka jako záběr: když poměr stran nesedí (portrét na šířku), celá fotka na rozmazaném
    pozadí z ní samotné – nic se neořízne (hlavy lidí); pak pomalý posun výřezu."""
    from PIL import Image

    with Image.open(shot.path) as im:
        iw, ih = im.size
    sw, sh = int(width * STILL_OVERSCAN) // 2 * 2, int(height * STILL_OVERSCAN) // 2 * 2
    fits = abs((iw / ih) / (width / height) - 1) < 0.18
    if fits:
        base = f"[0:v]scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh}[b]"
    else:
        base = (f"[0:v]split[a][f];[a]scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},"
                f"boxblur=40:4,eq=brightness=-0.12[bg];[f]scale={sw}:{sh}:force_original_aspect_ratio=decrease[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2[b]")
    x0, y0, x1, y1 = PANS[(pan or 0) % len(PANS)] if pan is not None else (0.5, 0.5, 0.5, 0.5)
    # u fotek jen poloviční dráha kolem středu – osoba nebo budova nesmí ujet z obrazu
    x0, y0, x1, y1 = (0.5 + (v - 0.5) * 0.5 for v in (x0, y0, x1, y1))
    prog = f"min(n/{max(1, frames - 1)},1)"
    graph = (f"{base};[b]crop={width}:{height}:x='(iw-ow)*({x0}+({x1 - x0})*{prog})':"
             f"y='(ih-oh)*({y0}+({y1 - y0})*{prog})',setsar=1,format=yuv420p[v]")
    _run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", str(FPS), "-i", str(shot.path),
          "-filter_complex", graph, "-map", "[v]", "-frames:v", str(frames), "-c:v", "libx264",
          "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(out)])


def _segment(shot: Shot, frames: int, width: int, height: int, out: Path, pan: int | None = None) -> None:
    """pan: index pohybu z PANS (pomalý posun výřezu, „Ken Burns“), None = statický záběr."""
    if shot.still and shot.path is not None:
        return _still(shot, frames, width, height, out, pan)
    dur = frames / FPS
    if pan is None:
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
              f"setsar=1,fps={FPS}")
    else:
        x0, y0, x1, y1 = PANS[pan % len(PANS)]
        sw, sh = int(width * OVERSCAN) // 2 * 2, int(height * OVERSCAN) // 2 * 2
        prog = f"min(n/{max(1, frames - 1)},1)"
        vf = (f"fps={FPS},scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},"
              f"crop={width}:{height}:x='(iw-ow)*({x0}+({x1 - x0})*{prog})':"
              f"y='(ih-oh)*({y0}+({y1 - y0})*{prog})',setsar=1")
    if shot.path is None:
        inp = ["-f", "lavfi", "-i", f"color=c=0x15171c:s={width}x{height}:r={FPS}"]
        vf = "setsar=1"
    else:
        inp = (["-stream_loop", "-1"] if shot.loop else []) + ["-ss", f"{shot.offset:.3f}", "-i", str(shot.path)]
    _run(["ffmpeg", "-y", "-v", "error", *inp, "-frames:v", str(frames), "-t", f"{dur:.3f}", "-vf", vf,
          "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(out)])


def compose(shots: list[tuple[Shot, float, float]], voice: Path, ass: Path, out: Path,
            width: int, height: int, music: Path | None, music_gap_db: float,
            bottom: Shot | None = None, *, motion: bool = False, grade: str = "none",
            progress_color: str | None = None, fonts_dir: Path | None = None,
            sfx: list[tuple[float, Path]] | None = None, sfx_gap_db: float = 12.0,
            overlays: list[tuple[Path, float, float]] | None = None) -> Path:
    """shots: [(záběr, start, end)] v sekundách hlasu, souvisle od 0 do konce hlasu.

    bottom: split-screen – záběry vyplní horní polovinu, `bottom` (souvislý gameplay) dolní.
    motion: pomalý pohyb kamery na stock záběrech (gameplay se nehýbe, má vlastní pohyb).
    progress_color: tenký ukazatel průběhu nahoře v této barvě (#RRGGBB), None = bez něj.
    sfx: [(čas, soubor)] zvukové efekty.
    overlays: [(vzor snímků PNG, start, konec)] animované infografiky přes záběr (pod titulky).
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
            pan = i if motion and shot.path is not None and shot.credit else None  # credit = stock záběr
            _segment(shot, frames, width, top_h, seg, pan)
            segs.append(seg)
        if bottom:
            _segment(bottom, round(shots[-1][2] * FPS), width, height - top_h, work / "bottom.mp4")
        (work / "list.txt").write_text("".join(f"file '{s.name}'\n" for s in segs))
        _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "list.txt",
              "-c", "copy", "video.mp4"], cwd=work)

        shutil.copy(ass, work / "subs.ass")
        total = shots[-1][2]
        ass_opt = "subs.ass"
        if fonts_dir and Path(fonts_dir).is_dir():  # fonty kanálu (libass je jinak nenajde)
            shutil.copytree(fonts_dir, work / "fonts", dirs_exist_ok=True)
            ass_opt += ":fontsdir=fonts"
        inputs = ["-i", "video.mp4"]
        if bottom:
            inputs += ["-i", "bottom.mp4"]
            chain = ["[0:v][1:v]vstack=inputs=2"]
        else:
            chain = ["[0:v]null"]
        if GRADES.get(grade):
            chain.append(GRADES[grade])
        video = ",".join(chain) + "[base]"
        vi = 2 if bottom else 1  # index vstupu s hlasem
        fx = sfx_track(sfx, voice, sfx_gap_db, total, work / "sfx.wav") if sfx else None
        audio_in, audio = _audio(vi, voice, music, music_gap_db, fx)
        oi = vi + audio_in.count("-i")  # infografiky jdou jako vstupy až za zvukem
        ov_inputs, cur = [], "[base]"
        for j, (pattern, start, end) in enumerate(overlays or []):
            dur = end - start
            n = len(list(Path(pattern).parent.glob("f_*.png")))
            hold = max(0.0, dur - n / FPS)
            ov_inputs += ["-framerate", str(FPS), "-i", str(Path(pattern).resolve())]
            video += (f";[{oi + j}:v]format=rgba,tpad=stop_mode=clone:stop_duration={hold:.3f},"
                      f"fade=t=out:st={max(0.0, dur - 0.3):.3f}:d=0.3:alpha=1,setpts=PTS+{start:.3f}/TB[o{j}];"
                      f"{cur}[o{j}]overlay=eof_action=pass:enable='between(t,{start:.3f},{end:.3f})'[ov{j}]")
            cur = f"[ov{j}]"
        if cur != "[base]":
            video += f";{cur}null[base2]"
        base = "[base2]" if cur != "[base]" else "[base]"
        if progress_color:
            c = progress_color.lstrip("#")
            video += (f";color=c=0x{c}:s={width}x10:r={FPS}:d={total:.3f}[bar];"
                      f"{base}[bar]overlay=x='-w+w*t/{total:.3f}':y=0:shortest=1[pb];[pb]ass={ass_opt}[v]")
        else:
            video += f";{base}ass={ass_opt}[v]"
        inputs += audio_in + ov_inputs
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
