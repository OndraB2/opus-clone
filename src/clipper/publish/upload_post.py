"""Upload-Post API: jeden požadavek publikuje na YouTube Shorts, TikTok i Instagram Reels.

Dokumentace: https://docs.upload-post.com/api/upload-video
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import httpx

from clipper.config import PublishConfig, get_settings

log = logging.getLogger(__name__)

BASE = "https://api.upload-post.com/api"


def _headers(extra: dict | None = None) -> dict:
    key = get_settings().upload_post_api_key
    if not key:
        raise RuntimeError("Chybí UPLOAD_POST_API_KEY")
    return {"Authorization": f"Apikey {key}", **(extra or {})}


def build_fields(cfg: PublishConfig, title: str, description: str, hashtags: list[str],
                 request_id: str, kind: str = "cut") -> list[tuple[str, str]]:
    """kind: cut (výstřižek) | short (AI short) | longform (jen YouTube, 16:9)."""
    tags = [h if h.startswith("#") else f"#{h}" for h in hashtags]
    platforms = ["youtube"] if kind == "longform" else cfg.platforms
    ai = kind in ("short", "longform")
    caption = " ".join([title, *tags]).strip()
    yt_title = title if len(title) <= 90 else title[:87].rstrip() + "…"
    fields: list[tuple[str, str]] = [
        ("user", cfg.profile),
        ("title", yt_title),
        ("async_upload", "true"),
        ("request_id", request_id),
        ("external_id", request_id),
    ]
    fields += [("platform[]", p) for p in platforms]
    if "youtube" in platforms:
        fields += [
            ("youtube_title", yt_title if kind == "longform" else f"{yt_title} #shorts"[:100]),
            ("youtube_description", "\n\n".join(x for x in [description, " ".join(tags)] if x)),
            ("privacyStatus", cfg.youtube_privacy),
        ]
        fields += [("tags[]", t.lstrip("#")) for t in tags]
    if "tiktok" in platforms:
        fields.append(("tiktok_title", caption[:2200]))
        if ai:
            fields.append(("is_aigc", "true"))  # označení AI obsahu (pravidla TikToku)
    if "instagram" in platforms:
        fields += [("instagram_title", "\n\n".join(x for x in [title, description, " ".join(tags)] if x)[:2200]),
                   ("media_type", "REELS")]
        if ai:
            fields.append(("is_ai_generated", "true"))
    return fields


def form_data(fields: list[tuple[str, str]]) -> dict[str, str | list[str]]:
    """Dvojice → slovník pro httpx multipart; opakovaná pole (platform[], tags[]) jako seznam."""
    out: dict[str, str | list[str]] = {}
    for k, v in fields:
        if k.endswith("[]"):
            out.setdefault(k, []).append(v)
        else:
            out[k] = v
    return out


def upload(video: Path, cfg: PublishConfig, title: str, description: str, hashtags: list[str],
           request_id: str, kind: str = "cut") -> dict:
    fields = build_fields(cfg, title, description, hashtags, request_id, kind)
    if get_settings().dry_run:
        log.info("[DRY RUN] Upload-Post %s: %s", video.name, fields)
        return {"success": True, "dry_run": True, "request_id": request_id}
    with video.open("rb") as f:
        r = httpx.post(
            f"{BASE}/upload",
            headers=_headers({"Idempotency-Key": request_id}),
            data=form_data(fields),
            files={"video": (video.name, f, "video/mp4")},
            timeout=httpx.Timeout(600, connect=30),
        )
    if r.status_code >= 400:
        raise RuntimeError(f"Upload-Post {r.status_code}: {r.text[:500]}")
    data = r.json()
    if not data.get("success", False):
        raise RuntimeError(f"Upload-Post odmítl upload: {json.dumps(data)[:500]}")
    return data


def status(request_id: str) -> dict:
    """Stav async uploadu: pending|queued|processing|in_progress|completed|failed|not_found."""
    if get_settings().dry_run:
        return {"status": "completed", "dry_run": True, "results": []}
    r = httpx.get(f"{BASE}/uploadposts/status", params={"request_id": request_id},
                  headers=_headers(), timeout=30)
    if r.status_code == 404:
        return {"status": "not_found"}
    r.raise_for_status()
    return r.json()
