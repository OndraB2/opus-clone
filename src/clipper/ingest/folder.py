"""Složka, do které klient (nebo sync z Drive/Dropboxu) nahrává videa."""

from __future__ import annotations

import logging
import time

from clipper.config import ClientConfig
from clipper.download import VIDEO_EXTS
from clipper.ingest import add_video

log = logging.getLogger(__name__)


def poll(cfg: ClientConfig) -> int:
    folder = cfg.sources.folder
    if not folder or not folder.exists():
        return 0
    new = 0
    for p in sorted(folder.iterdir()):
        if p.suffix.lower() not in VIDEO_EXTS or p.name.startswith("."):
            continue
        if time.time() - p.stat().st_mtime < 120:
            continue  # soubor se možná ještě nahrává
        _, added = add_video(cfg.name, str(p), p.stem)
        if added:
            log.info("Nový soubor %s", p.name)
            new += 1
    return new
