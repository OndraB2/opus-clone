"""Globální nastavení (.env) a konfigurace klientů (config/clients/*.yaml)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_ignore_empty: prázdné "KLIC=" v .env = nenastaveno (jinak by z YTDLP_COOKIES= byla cesta ".")
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    data_dir: Path = Path("data")
    clients_dir: Path = Path("config/clients")

    # Claude (klíč čte SDK samo z ANTHROPIC_API_KEY)
    claude_model: str = "claude-opus-5-5"
    claude_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"

    # Přepis
    transcriber: Literal["groq", "local"] = "groq"
    groq_api_key: str | None = None
    groq_model: str = "whisper-large-v3"
    local_whisper_model: str = "large-v3-turbo"

    # yt-dlp
    ytdlp_cookies: Path | None = None
    ytdlp_proxy: str | None = None
    ytdlp_js_runtimes: str = "deno,node"
    ytdlp_max_height: int = 1080

    # Publikace a notifikace
    upload_post_api_key: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    dry_run: bool = False

    @property
    def db_path(self) -> Path:
        return self.data_dir / "clipper.db"


class SubtitleStyle(BaseModel):
    font: str = "DejaVu Sans"
    fonts_dir: Path | None = None
    size: int = 84
    color: str = "#FFFFFF"
    highlight: str = "#FFD400"
    outline_color: str = "#000000"
    outline: int = 6
    shadow: int = 2
    bold: bool = True
    uppercase: bool = True
    position_y: float = 0.70  # svislá pozice středu titulku (0 = nahoře, 1 = dole)
    max_words: int = 3
    max_chars: int = 20


class Sources(BaseModel):
    youtube_channels: list[str] = Field(default_factory=list)  # channel_id (UC…)
    folder: Path | None = None
    backfill: bool = False  # při prvním načtení kanálu zpracovat i starší videa
    min_source_duration: int = 240  # kratší videa (Shorts) přeskočit


class PublishConfig(BaseModel):
    enabled: bool = False
    profile: str = ""  # Upload-Post "user" (profil klienta)
    platforms: list[Literal["youtube", "tiktok", "instagram"]] = Field(
        default_factory=lambda: ["youtube", "tiktok", "instagram"]
    )
    timezone: str = "Europe/Prague"
    slots: list[str] = Field(default_factory=lambda: ["10:00", "18:00"])
    max_per_day: int = 2
    youtube_privacy: Literal["public", "unlisted", "private"] = "public"


class ClientConfig(BaseModel):
    name: str
    clips_per_video: int = 3
    min_duration: float = 25
    max_duration: float = 60
    instructions: str = ""  # doplňující pokyny pro výběr klipů (tón, témata, publikum)
    subtitles: SubtitleStyle = Field(default_factory=SubtitleStyle)
    logo: Path | None = None
    sources: Sources = Field(default_factory=Sources)
    publish: PublishConfig = Field(default_factory=PublishConfig)
    approval: Literal["auto", "telegram"] = "auto"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def load_clients() -> dict[str, ClientConfig]:
    clients: dict[str, ClientConfig] = {}
    for path in sorted(get_settings().clients_dir.glob("*.yaml")):
        data = yaml.safe_load(path.read_text()) or {}
        data.setdefault("name", path.stem)
        cfg = ClientConfig.model_validate(data)
        clients[cfg.name] = cfg
    return clients


def get_client(name: str) -> ClientConfig:
    clients = load_clients()
    if name not in clients:
        raise KeyError(f"Klient '{name}' nemá konfiguraci v {get_settings().clients_dir}/")
    return clients[name]
