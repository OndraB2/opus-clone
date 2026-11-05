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
    source: str  # URL nebo cesta k souboru (u podcastu přímý odkaz na audio)
    page_url: str = ""  # veřejná stránka zdroje pro popisky (u podcastu stránka epizody z RSS)
    title: str = ""
    duration: float = 0
    language: str = ""
    status: VideoStatus = Field(default=VideoStatus.DISCOVERED, index=True)
    error: str = ""
    attempts: int = 0
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class ClipKind(StrEnum):
    CUT = "cut"  # výstřižek z videa (režim clips)
    SHORT = "short"  # vlastní short s AI hlasem (režim explainer)
    LONGFORM = "longform"  # týdenní kompilace na šířku


class Clip(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    video_id: str = Field(foreign_key="video.id", index=True)
    idx: int
    kind: ClipKind = Field(default=ClipKind.CUT, index=True)
    payload_json: str = "{}"  # scénář apod. (explainer)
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

    @property
    def payload(self) -> dict:
        return json.loads(self.payload_json or "{}")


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

        from sqlalchemy import event

        @event.listens_for(_engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _):  # worker a webový panel zapisují souběžně
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.close()
        import clipper.costs  # noqa: F401 – registruje tabulku Cost do metadat
        import clipper.experiments  # noqa: F401 – tabulka ShortStat
        SQLModel.metadata.create_all(_engine)
        _migrate(_engine)
    return _engine


# Sloupce přidané po prvním vydání: create_all je do existující tabulky nepřidá.
_MIGRATIONS = {
    # SQLAlchemy ukládá do sloupce jméno enumu (CUT), ne hodnotu
    "video": {"page_url": "VARCHAR NOT NULL DEFAULT ''"},
    "clip": {"kind": "VARCHAR NOT NULL DEFAULT 'CUT'", "payload_json": "VARCHAR NOT NULL DEFAULT '{}'"},
}


def _migrate(eng) -> None:
    with eng.begin() as conn:
        for table, cols in _MIGRATIONS.items():
            have = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            if not have:  # tabulka neexistuje (vytvoří ji create_all se všemi sloupci)
                continue
            for col, ddl in cols.items():
                if col not in have:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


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
    "Clip", "ClipKind", "ClipStatus", "KV", "Post", "PostStatus", "Session", "Video", "VideoStatus",
    "engine", "kv_get", "kv_set", "select", "session", "utcnow",
]
