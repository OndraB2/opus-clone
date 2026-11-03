FROM python:3.12-slim-bookworm

# ffmpeg (render), fonty pro titulky (vč. české diakritiky)
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg fonts-dejavu-core fontconfig ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

# Deno: JS runtime, který yt-dlp potřebuje pro plnou podporu YouTube
COPY --from=denoland/deno:bin-2.8.3 /deno /usr/local/bin/deno
COPY --from=ghcr.io/astral-sh/uv:0.13.3 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1

# EXTRAS=local přidá faster-whisper pro přepis bez API (na CPU pomalé)
ARG EXTRAS=""
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project ${EXTRAS:+--extra $EXTRAS}
COPY src ./src
RUN uv sync --frozen --no-dev ${EXTRAS:+--extra $EXTRAS}

CMD ["clipper", "worker"]
