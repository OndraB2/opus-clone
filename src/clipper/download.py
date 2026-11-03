"""Stahování přes yt-dlp: metadata (+heatmapa), audio pro přepis a jen vybrané úseky videa."""

from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path

import yt_dlp
from yt_dlp.utils import download_range_func

from clipper.config import get_settings

log = logging.getLogger(__name__)

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}


def video_dir(video_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", video_id)
    d = get_settings().data_dir / "videos" / safe
    d.mkdir(parents=True, exist_ok=True)
    return d


def is_local(source: str) -> bool:
    return Path(source).suffix.lower() in VIDEO_EXTS and Path(source).exists()


def _base_opts() -> dict:
    s = get_settings()
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "js_runtimes": {r.strip(): {} for r in s.ytdlp_js_runtimes.split(",") if r.strip()},
        "retries": 5,
        "fragment_retries": 5,
    }
    if s.ytdlp_cookies:
        opts["cookiefile"] = str(s.ytdlp_cookies)
    if s.ytdlp_proxy:
        opts["proxy"] = s.ytdlp_proxy
    return opts


def fetch_info(url: str, out_dir: Path) -> dict:
    """Stáhne jen metadata (žádné video). Výsledek cachuje do info.json."""
    cache = out_dir / "info.json"
    if cache.exists():
        return json.loads(cache.read_text())
    with yt_dlp.YoutubeDL({**_base_opts(), "skip_download": True}) as ydl:
        info = ydl.sanitize_info(ydl.extract_info(url, download=False))
    keep = {k: info.get(k) for k in (
        "id", "title", "duration", "heatmap", "chapters", "language", "uploader",
        "channel_id", "webpage_url", "width", "height", "live_status", "description",
    )}
    cache.write_text(json.dumps(keep, ensure_ascii=False, indent=1))
    return keep


def probe(path: Path) -> dict:
    """ffprobe: délka, rozměry a fps prvního video streamu."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate:format=duration",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    data = json.loads(out)
    st = (data.get("streams") or [{}])[0]
    num, _, den = (st.get("r_frame_rate") or "30/1").partition("/")
    return {
        "duration": float(data.get("format", {}).get("duration") or 0),
        "width": st.get("width", 0),
        "height": st.get("height", 0),
        "fps": float(num) / float(den or 1) if float(den or 1) else 30.0,
    }


def _download_direct(url: str, out_dir: Path) -> str:
    """Přímé stažení souboru (audio z RSS podcastu), bez yt-dlp."""
    import httpx

    path = out_dir / "audio_src.bin"
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(300, connect=30),
                      headers={"User-Agent": "clipper/0.1"}) as r:
        r.raise_for_status()
        with path.open("wb") as f:
            for chunk in r.iter_bytes(1 << 16):
                f.write(chunk)
    return str(path)


def extract_audio(source: str, out_dir: Path, direct: bool = False) -> Path:
    """Audio pro přepis: 16 kHz mono MP3 32 kb/s (~14 MB/hod, vejde se do API limitů).

    direct=True: source je přímý odkaz na audio (epizoda podcastu z RSS).
    """
    target = out_dir / "audio.mp3"
    if target.exists():
        return target
    if is_local(source):
        src = source
    elif direct:
        src = _download_direct(source, out_dir)
    else:
        tmpl = str(out_dir / "audio_src.%(ext)s")
        with yt_dlp.YoutubeDL({**_base_opts(), "format": "bestaudio/best", "outtmpl": tmpl}) as ydl:
            info = ydl.extract_info(source, download=True)
            src = ydl.prepare_filename(info)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", src, "-vn", "-ac", "1", "-ar", "16000",
         "-b:a", "32k", str(target)],
        check=True,
    )
    if not is_local(source):
        Path(src).unlink(missing_ok=True)
    return target


def fetch_section(source: str, start: float, end: float, out_path: Path, margin: float = 1.0) -> tuple[Path, float]:
    """Získá úsek videa [start-margin, end+margin] v nejlepší kvalitě.

    Vrací (soubor, čas začátku souboru v sekundách původního videa). Přesný střih
    se dělá až při renderu, takže margin chrání před nepřesností klíčových snímků.
    """
    if is_local(source):
        # Lokální soubor: render stříhá přesně přímo ze zdroje, nic nekopírujeme.
        return Path(source), 0.0

    sec_start = max(0.0, start - margin)
    sec_end = end + margin
    if out_path.exists():
        return out_path, sec_start

    h = get_settings().ytdlp_max_height
    opts = {
        **_base_opts(),
        "format": f"bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/bv*[height<={h}]+ba/b[height<={h}]/b",
        "outtmpl": str(out_path.with_suffix(".%(ext)s")),
        "merge_output_format": "mp4",
        "download_ranges": download_range_func(None, [(sec_start, sec_end)]),
        "force_keyframes_at_cuts": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(source, download=True)
        got = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
    if got != out_path and got.exists():
        got.rename(out_path)
    if not out_path.exists():
        raise RuntimeError(f"yt-dlp nevytvořil {out_path}")
    return out_path, sec_start
