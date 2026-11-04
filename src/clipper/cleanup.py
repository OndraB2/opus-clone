"""Úklid disku: stará stock videa, zastaralé hledání, audio po přepisu a zamítnuté klipy.

Hotové (schválené / publikované) klipy a přepisy se nemažou.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from clipper.config import get_settings
from clipper.db import Clip, ClipStatus, Video, VideoStatus, select, session
from clipper.download import video_dir

log = logging.getLogger(__name__)


def _older_than(p: Path, days: float, now: float) -> bool:
    return now - p.stat().st_mtime > days * 86400


def cleanup(dry_run: bool = False) -> dict:
    s = get_settings()
    now = time.time()
    stats = {"files": 0, "bytes": 0}

    def drop(p: Path, why: str) -> None:
        size = p.stat().st_size
        stats["files"] += 1
        stats["bytes"] += size
        log.debug("%s %s (%s, %.1f MB)", "[dry] smazat" if dry_run else "Mažu", p, why, size / 1e6)
        if not dry_run:
            p.unlink(missing_ok=True)

    broll = s.data_dir / "broll"
    if broll.exists():
        # mtime = poslední použití (BrollPicker při každém použití volá os.utime)
        for p in broll.glob("*.mp4"):
            if _older_than(p, s.broll_keep_days, now):
                drop(p, f"záběr nepoužit {s.broll_keep_days}+ dní")
        for p in (broll / "search").glob("*.json"):
            if _older_than(p, s.search_cache_days, now):
                drop(p, "zastaralé hledání")

    with session() as ses:
        videos = list(ses.exec(select(Video).where(Video.status.not_in(
            [VideoStatus.DISCOVERED, VideoStatus.FAILED]))))
        rejected = list(ses.exec(select(Clip).where(Clip.status == ClipStatus.REJECTED, Clip.file_path != "")))
    for v in videos:
        d = video_dir(v.id)
        if not (d / "transcript.json").exists():
            continue
        for p in [*d.glob("audio.mp3"), *d.glob("audio_src.*")]:  # přepis je uložený, audio už netřeba
            if _older_than(p, 2, now):
                drop(p, "audio po přepisu")
    for c in rejected:
        p = Path(c.file_path)
        if p.exists() and _older_than(p, s.rejected_keep_days, now):
            drop(p, "zamítnutý klip")
            if not dry_run:
                with session() as ses:
                    db_clip = ses.get(Clip, c.id)
                    db_clip.file_path = ""
                    ses.add(db_clip)
                    ses.commit()

    log.info("Úklid%s: %d souborů, %.1f GB", " (nanečisto)" if dry_run else "", stats["files"],
             stats["bytes"] / 1e9)
    return stats
