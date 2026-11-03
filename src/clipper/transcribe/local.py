"""Lokální přepis přes faster-whisper (GPU, když funguje, jinak CPU int8). Záloha bez API."""

from __future__ import annotations

import logging
from pathlib import Path

from clipper.config import get_settings
from clipper.transcribe import Segment, Transcript, Word

log = logging.getLogger(__name__)


def _run(audio: Path, device: str, compute_type: str) -> Transcript:
    from faster_whisper import WhisperModel  # volitelná závislost: uv sync --extra local

    model = WhisperModel(get_settings().local_whisper_model, device=device, compute_type=compute_type)
    segs, info = model.transcribe(str(audio), word_timestamps=True, vad_filter=True)
    words: list[Word] = []
    segments: list[Segment] = []
    for sg in segs:  # generátor – samotný přepis běží až tady
        segments.append(Segment(text=sg.text.strip(), s=sg.start, e=sg.end))
        for w in sg.words or []:
            if w.word.strip():
                words.append(Word(w=w.word.strip(), s=w.start, e=w.end))
    log.info("Lokální přepis (%s): jazyk %s, %d slov", device, info.language, len(words))
    return Transcript(language=info.language, words=words, segments=segments)


def transcribe_local(audio: Path) -> Transcript:
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            return _run(audio, "cuda", "int8_float16")
    except Exception as e:  # noqa: BLE001 – chybějící CUDA knihovny, málo VRAM…
        log.warning("GPU přepis selhal (%s), přecházím na CPU", e)
    return _run(audio, "cpu", "int8")
