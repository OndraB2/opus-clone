"""Testy nesmí číst skutečný .env (API klíče) ani sahat na produkční data."""

import pytest

KEYS = ["ANTHROPIC_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "ELEVENLABS_API_KEY", "PEXELS_API_KEY",
        "PIXABAY_API_KEY", "UPLOAD_POST_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
        "PODCASTINDEX_KEY", "PODCASTINDEX_SECRET", "DATA_DIR", "CLIENTS_DIR"]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    import clipper.db as db
    from clipper.config import get_settings

    monkeypatch.chdir(tmp_path)  # .env i data/ se hledají relativně k cwd → žádné nejsou
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    get_settings.cache_clear()
    db._engine = None
    yield
    get_settings.cache_clear()
    db._engine = None


@pytest.fixture(autouse=True)
def fresh_costs_config():
    from clipper import costs
    costs.config.cache_clear()
    yield
    costs.config.cache_clear()
