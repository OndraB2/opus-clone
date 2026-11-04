"""Zdroje videí: YouTube RSS, složka se soubory, ruční přidání."""

from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path

from clipper.db import Video, VideoStatus, session

log = logging.getLogger(__name__)

YT_ID = re.compile(r"(?:v=|youtu\.be/|shorts/|live/|embed/)([A-Za-z0-9_-]{11})")


def video_id_for(source: str) -> str:
    if Path(source).exists():
        p = Path(source).resolve()
        h = hashlib.sha1(f"{p}:{p.stat().st_size}".encode()).hexdigest()[:16]
        return f"file:{h}"
    m = YT_ID.search(source)
    if m:
        return f"yt:{m.group(1)}"
    return "url:" + hashlib.sha1(source.encode()).hexdigest()[:16]


def add_video(client: str, source: str, title: str = "",
              status: VideoStatus = VideoStatus.DISCOVERED, vid: str | None = None,
              page_url: str = "") -> tuple[Video, bool]:
    """Přidá video do fronty. Vrací (video, nově_přidáno)."""
    vid = vid or video_id_for(source)
    if Path(source).exists():
        source = str(Path(source).resolve())
    with session() as s:
        existing = s.get(Video, vid)
        if existing:
            return existing, False
        v = Video(id=vid, client=client, source=source, title=title, status=status, page_url=page_url)
        s.add(v)
        s.commit()
        s.refresh(v)
        return v, True
