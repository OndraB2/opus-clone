"""Převod scénáře na řeč: OpenAI TTS (výchozí), ElevenLabs nebo offline Piper (zdarma)."""

from __future__ import annotations

import logging
import re
import subprocess
import tempfile
import time
import wave
from pathlib import Path

import httpx

from clipper.config import get_settings

log = logging.getLogger(__name__)

DEFAULT_VOICES = {
    "openai": ["onyx", "nova", "ash"],
    "elevenlabs": ["JBFqnCBsd6RMkjVDRZzb"],  # „George“ z výchozí knihovny; vlastní ID z elevenlabs.io
    "piper": ["en_US-ryan-high", "en_US-lessac-high"],
}
MAX_CHARS = 3500  # bezpečně pod limity API; delší text (long-form) se dělí po větách


def voices_for(provider: str, configured: list[str]) -> list[str]:
    return configured or DEFAULT_VOICES[provider]


def _chunks(text: str) -> list[str]:
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    out, cur = [], ""
    for s in sentences:
        if cur and len(cur) + len(s) + 1 > MAX_CHARS:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


def _post_audio(url: str, headers: dict, payload: dict, params: dict | None = None) -> bytes:
    for attempt in range(5):
        r = httpx.post(url, headers=headers, json=payload, params=params, timeout=180)
        if r.status_code == 429 or r.status_code >= 500:
            wait = float(r.headers.get("retry-after", 2 ** attempt * 3))
            log.warning("TTS %s, čekám %.0fs", r.status_code, wait)
            time.sleep(wait)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"TTS {r.status_code}: {r.text[:300]}")
        return r.content
    raise RuntimeError("TTS: opakovaně selhal požadavek")


def _openai(text: str, voice: str, instructions: str, out: Path) -> None:
    s = get_settings()
    if not s.openai_api_key:
        raise RuntimeError("Chybí OPENAI_API_KEY (nebo nastav explainer.tts_provider: piper)")
    audio = _post_audio(
        "https://api.openai.com/v1/audio/speech",
        {"Authorization": f"Bearer {s.openai_api_key}"},
        {"model": s.openai_tts_model, "input": text, "voice": voice,
         "instructions": instructions, "response_format": "mp3"},
    )
    out.write_bytes(audio)


def _elevenlabs(text: str, voice: str, out: Path) -> None:
    s = get_settings()
    if not s.elevenlabs_api_key:
        raise RuntimeError("Chybí ELEVENLABS_API_KEY")
    audio = _post_audio(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
        {"xi-api-key": s.elevenlabs_api_key},
        {"text": text, "model_id": s.elevenlabs_model},
        params={"output_format": "mp3_44100_128"},
    )
    out.write_bytes(audio)


_piper_cache: dict = {}


def _piper(text: str, voice: str, out: Path) -> None:
    from piper import PiperVoice  # volitelná závislost: uv sync --extra tts
    from piper.download_voices import download_voice

    models = get_settings().data_dir / "models" / "piper"
    models.mkdir(parents=True, exist_ok=True)
    if not (models / f"{voice}.onnx").exists():
        log.info("Stahuji Piper hlas %s", voice)
        download_voice(voice, models)
    if voice not in _piper_cache:
        _piper_cache[voice] = PiperVoice.load(models / f"{voice}.onnx")
    wav = out.with_suffix(".wav")
    with wave.open(str(wav), "wb") as wf:
        _piper_cache[voice].synthesize_wav(text, wf)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-b:a", "160k", str(out)], check=True)
    wav.unlink(missing_ok=True)


def synthesize(text: str, provider: str, voice: str, instructions: str, out: Path) -> Path:
    """Namluví text do MP3. Dlouhý text rozdělí po větách a části spojí."""
    parts = _chunks(text)
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for i, chunk in enumerate(parts):
            f = Path(tmp) / f"part_{i:03d}.mp3"
            if provider == "openai":
                _openai(chunk, voice, instructions, f)
            elif provider == "elevenlabs":
                _elevenlabs(chunk, voice, f)
            else:
                _piper(chunk, voice, f)
            files.append(f)
        if len(files) == 1:
            out.write_bytes(files[0].read_bytes())
        else:
            lst = Path(tmp) / "list.txt"
            lst.write_text("".join(f"file '{f}'\n" for f in files))
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                            "-c:a", "libmp3lame", "-b:a", "160k", str(out)], check=True)
    log.info("TTS %s/%s: %d znaků → %s", provider, voice, len(text), out.name)
    if provider in ("openai", "elevenlabs"):
        from clipper import costs
        from clipper.download import probe
        minutes = probe(out)["duration"] / 60
        costs.record(f"{provider}_tts" if provider == "openai" else "elevenlabs",
                     costs.tts_cost(provider, len(text), minutes), round(minutes, 2), "min",
                     note=f"{voice}, {len(text)} znaků")
    return out
