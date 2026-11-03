"""SQLite modely a stavy. DB slouží zároveň jako fronta úloh."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum

from sqlmodel import Field, Session, SQLModel, create_engine, select

from clipper.config import get_settings


def utcnow() -> datetime:
    return datetime.now(UTC)


class VideoStatus(StrEnum):
    DISCOVERED = "discovered"
    TRANSCRIBED = "transcribed"
    SELECTED = "selected"
    DONE = "done"  # všechny klipy vyrenderované
    SKIPPED = "skipped"
    FAILED = "failed"


class ClipStatus(StrEnum):
    PLANNED = "planned"
    RENDERED = "rendered"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"  # čeká na přidělení slotů
    SCHEDULED = "scheduled"
    PUBLISHED = "published"
    REJECTED = "rejected"
    FAILED = "failed"


class PostStatus(StrEnum):
    SCHEDULED = "scheduled"
    UPLOADING = "uploading"  # odesláno agregátoru, čekáme na výsledek
    PUBLISHED = "published"
    FAILED = "failed"


class Video(SQLModel, table=True):
    id: str = Field(primary_key=True)  # "yt:<id>" nebo "file:<hash>"
    client: str = Field(index=True)
    source: str  # URL nebo cesta k souboru
    title: str = ""
    duration: float = 0
    language: str = ""
    status: VideoStatus = Field(default=VideoStatus.DISCOVERED, index=True)
    error: str = ""
    attempts: int = 0
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Clip(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    video_id: str = Field(foreign_key="video.id", index=True)
    idx: int
    start: float
    end: float
    score: int = 0
    hook_text: str = ""
    title: str = ""
    description: str = ""
    hashtags_json: str = "[]"
    file_path: str = ""
    status: ClipStatus = Field(default=ClipStatus.PLANNED, index=True)
    error: str = ""
    created_at: datetime = Field(default_factory=utcnow)

    @property
    def hashtags(self) -> list[str]:
        return json.loads(self.hashtags_json)

    @property
    def duration(self) -> float:
        return self.end - self.start


class Post(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    clip_id: int = Field(foreign_key="clip.id", index=True)
    client: str
    scheduled_at: datetime  # UTC
    status: PostStatus = Field(default=PostStatus.SCHEDULED, index=True)
    request_id: str = ""  # idempotence u agregátoru
    response: str = ""
    error: str = ""
    attempts: int = 0


class KV(SQLModel, table=True):
    """Drobný stav (offset Telegramu, inicializované RSS kanály…)."""

    key: str = Field(primary_key=True)
    value: str


_engine = None


def engine():
    global _engine
    if _engine is None:
        s = get_settings()
        s.data_dir.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(f"sqlite:///{s.db_path}", connect_args={"timeout": 30})
        SQLModel.metadata.create_all(_engine)
    return _engine


def session() -> Session:
    return Session(engine(), expire_on_commit=False)


def kv_get(key: str, default: str | None = None) -> str | None:
    with session() as s:
        row = s.get(KV, key)
        return row.value if row else default


def kv_set(key: str, value: str) -> None:
    with session() as s:
        s.merge(KV(key=key, value=value))
        s.commit()


__all__ = [
    "Clip", "ClipStatus", "KV", "Post", "PostStatus", "Session", "Video", "VideoStatus",
    "engine", "kv_get", "kv_set", "select", "session", "utcnow",
]
