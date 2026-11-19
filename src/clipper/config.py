"""Globální nastavení (.env) a konfigurace klientů (config/clients/*.yaml)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_ignore_empty: prázdné "KLIC=" v .env = nenastaveno (jinak by z YTDLP_COOKIES= byla cesta ".")
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    @field_validator("*", mode="before")
    @classmethod
    def _drop_comment_values(cls, v):
        # Docker Compose u „KEY=   # komentář“ předá jako hodnotu samotný komentář → brát jako prázdné
        if isinstance(v, str) and v.lstrip().startswith("#"):
            return None
        return v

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

    # Explainer režim: hlas a záběry
    openai_api_key: str | None = None
    openai_tts_model: str = "gpt-4o-mini-tts"
    elevenlabs_api_key: str | None = None
    elevenlabs_model: str = "eleven_multilingual_v2"
    pexels_api_key: str | None = None
    pixabay_api_key: str | None = None
    # Úklid disku (clipper cleanup / worker denně)
    broll_keep_days: int = 30  # stažené stock záběry nepoužité tak dlouho se smažou
    search_cache_days: int = 7  # výsledky hledání se po tolika dnech obnoví (Pixabay chce min. 24 h)
    rejected_keep_days: int = 7  # soubory zamítnutých klipů
    published_keep_days: int = 30  # soubory publikovaných videí (už jsou na YouTube)
    # Wikimedia vyžaduje v User-Agent kontakt (e-mail nebo web): https://w.wiki/4wJS
    wikimedia_contact: str | None = None
    podcastindex_key: str | None = None
    podcastindex_secret: str | None = None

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
    title_box: bool = False  # úvodní nadpis v pruhu barvy kanálu (highlight) místo bílého textu


class DiscoverConfig(BaseModel):
    """Automatické hledání epizod v žebříčcích podcastů (jen pro mode: explainer)."""

    enabled: bool = False
    provider: Literal["apple_charts", "podcastindex"] = "apple_charts"
    country: str = "us"
    categories: list[str] = Field(default_factory=lambda: ["Business", "Technology"])
    top_n: int = 30  # kolik podcastů z žebříčku každé kategorie
    episodes_per_day: int = 3  # rozpočet: kolik epizod denně zpracovat
    max_age_days: int = 4  # jen čerstvé epizody
    max_candidates: int = 80  # kolik epizod poslat Claude k ohodnocení
    min_score: int = 60
    blocklist: list[str] = Field(default_factory=list)  # části názvů podcastů, které nechceš


class BookSource(BaseModel):
    gutenberg_id: int  # ID knihy na gutenberg.org (volné dílo)
    title: str = ""  # prázdné = z hlavičky souboru
    author: str = ""
    skip_parts: int = 0  # přeskočit úvodní části (předmluva / životopis od překladatele)


class BooksConfig(BaseModel):
    """Zdroj: knihy, které jsou volným dílem (Project Gutenberg) – každý den další část."""

    enabled: bool = False
    items: list[BookSource] = Field(default_factory=list)
    parts_per_day: int = 1  # kolik částí denně zpracovat (1 část → shorts_per_episode shortů)
    words_per_part: int = 3500


class Sources(BaseModel):
    youtube_channels: list[str] = Field(default_factory=list)  # channel_id (UC…)
    discover: DiscoverConfig = Field(default_factory=DiscoverConfig)
    books: BooksConfig = Field(default_factory=BooksConfig)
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
    # Štítek „Altered or synthetic content“ na YouTube. Podle YouTube jen pro realistický obsah, který
    # může klamat (skutečná osoba říká, co neřekla; upravený záznam skutečné události; realistická
    # vymyšlená scéna; hudba jako hlavní obsah). Neutrální AI vypravěč nad stock záběry mezi ně nepatří.
    youtube_ai_label: bool = False
    # Kategorie YouTube (categoryId): 22 People & Blogs (výchozí YouTube), 27 Education,
    # 28 Science & Technology, 24 Entertainment
    youtube_category: str = "22"


class LongformConfig(BaseModel):
    enabled: bool = False
    weekday: int = 6  # 0 = pondělí … 6 = neděle (den, kdy se kompilace sestaví)
    ideas: int = 6  # kolik nápadů z týdne spojit do jednoho videa
    publish_time: str = "17:00"  # čas publikace (v publish.timezone)


class WikiConfig(BaseModel):
    """Dlouhá videa (8–10 min) z článků Wikipedie – příběhy firem a zakladatelů."""

    enabled: bool = False
    weekdays: list[int] = Field(default_factory=lambda: [2, 5])  # 0 = pondělí; výchozí středa + sobota
    topics: list[str] = Field(default_factory=list)  # vlastní fronta článků; prázdná = navrhne Claude
    min_article_chars: int = 8000  # kratší články nemají dost látky
    # Návrhy od Claude seřadit podle zájmu: čtenost článku za posledních 60 dní (Wikimedia Pageviews)
    # a zvýhodnit témata, kterým čtenost zrovna roste (ve zprávách). Vlastní fronta se neřadí.
    rank_by_views: bool = True
    min_daily_views: int = 200  # méně čtené články jen tehdy, když nic jiného neprojde


class ThumbnailConfig(BaseModel):
    """Miniatura dlouhých videí (1280×720): stock fotka + krátký text v barvách kanálu."""

    enabled: bool = True
    font: Path = Path("assets/brand/fonts/Montserrat.ttf")
    font_weight: str = "Black"  # pojmenovaná varianta variabilního fontu
    uppercase: bool = True
    logo: Path | None = Path("assets/brand/logo_mark_transparent.png")


class ExperimentsConfig(BaseModel):
    """Experimenty u shortů: každý short dostane náhodně jednu variantu, vyhodnocení je v panelu.

    Prázdný seznam = experiment vypnutý. Testovat najednou jen 1–2 věci (jinak málo dat na variantu).
    """

    hook: list[Literal["question", "number", "contrarian", "story"]] = Field(default_factory=list)
    background: list[Literal["stock", "gameplay", "mix"]] = Field(default_factory=list)
    # cta = dosavadní ~45 s s mluvenou výzvou k odběru na konci; loop = ~25 s bez výzvy,
    # poslední věta plynule navazuje na první (short se přehraje znovu, aniž by si toho divák všiml)
    ending: list[Literal["cta", "loop"]] = Field(default_factory=list)


class ExplainerConfig(BaseModel):
    """Vlastní videa: nápad z podcastu → původní scénář → AI hlas → záběry na pozadí."""

    language: str = "English"
    niche: str = ""  # např. "business, startups, money" – pomáhá výběru nápadů
    shorts_per_episode: int = 4
    min_score: int = 65
    tts_provider: Literal["openai", "elevenlabs", "piper"] = "openai"
    # Volitelně jiný hlas pro dlouhá videa (např. shorty přes ElevenLabs, dokumenty levněji přes OpenAI).
    # None = stejně jako shorty.
    longform_tts_provider: Literal["openai", "elevenlabs", "piper"] | None = None
    longform_voices: list[str] = Field(default_factory=list)
    voices: list[str] = Field(default_factory=list)  # prázdné = výchozí hlasy poskytovatele
    voice_instructions: str = (
        "Confident, energetic storyteller. Brisk, natural short-form pace, clear emphasis on key words, "
        "no exaggerated hype.")
    max_seconds: float = 59.0  # delší hlas shortu se mírně zrychlí (max. o 20 %)
    # Kolik slov po sobě smí scénář převzít ze zdroje. Podcasty: přísně (vlastní slova);
    # knihy, které jsou volným dílem, mohou citovat (např. 30).
    max_copied_words: int = 9
    background: Literal["pexels", "stock", "gameplay", "mix"] = "mix"  # pexels = stock (Pexels/Pixabay)
    # full = záběry přes celou obrazovku; split = nahoře záběry k tématu, dole souvislý gameplay
    layout: Literal["full", "split"] = "full"
    gameplay_dir: Path = Path("assets/gameplay")
    gameplay_ratio: float = 0.3  # v režimu mix: podíl segmentů s gameplayem
    stock_reuse_days: int = 30  # stejný stock záběr znovu nejdřív po tolika dnech (když je z čeho vybírat)
    music_dir: Path | None = Path("assets/music")
    # O kolik dB je hudba tišší než hlas. Každá skladba i hlas se změří (LUFS), takže odstup je stejný
    # bez ohledu na to, jak hlasitě je skladba nahraná. Větší číslo = tišší hudba (běžně 16–24).
    music_gap_db: float = 18.0
    # Vzhled: pomalý pohyb kamery na stock záběrech, barevné ladění kanálu, ukazatel průběhu u shortů
    motion: bool = True
    grade: Literal["none", "warm", "punchy"] = "none"
    progress_bar: bool = True
    # Zvukové efekty u shortů: podsložky whoosh/ (střih), pop/ (klíčové slovo), hit/ (začátek).
    # Hlasitost se měří jako u hudby; sfx_gap_db = o kolik dB jsou efekty tišší než hlas.
    sfx_dir: Path | None = Path("assets/sfx")
    sfx_gap_db: float = 12.0
    # Kontrola záběrů: Claude z náhledů několika kandidátů vybere ten, který k větě opravdu sedí.
    verify_broll: bool = True
    verify_model: str = "claude-haiku-5-5"  # levný model stačí (≈ 0,001 $ za short)
    verify_candidates: int = 6  # kandidátů na větu, střídavě ze všech hledaných výrazů
    cta: str = "Follow for more ideas like this."
    longform: LongformConfig = Field(default_factory=LongformConfig)
    wiki: WikiConfig = Field(default_factory=WikiConfig)
    thumbnail: ThumbnailConfig = Field(default_factory=ThumbnailConfig)
    experiments: ExperimentsConfig = Field(default_factory=ExperimentsConfig)


class ClientConfig(BaseModel):
    name: str
    display_name: str = ""  # název kanálu v panelu (prázdné = name)
    color: str = ""  # barva kanálu v panelu (#RRGGBB)
    mode: Literal["clips", "explainer"] = "clips"
    explainer: ExplainerConfig = Field(default_factory=ExplainerConfig)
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
