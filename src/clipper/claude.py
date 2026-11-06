"""Společné volání Claude se strukturovaným výstupem (Pydantic), fallbacky a logem ceny."""

from __future__ import annotations

import logging
from typing import TypeVar

import anthropic
from pydantic import BaseModel

from clipper.config import get_settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# $ za milion tokenů (vstup, výstup) – jen pro odhad ceny v logu
PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}


def parse(system: str, user: str | list[dict], schema: type[T], label: str, max_tokens: int = 32000,
          model: str | None = None, effort: str | None = None) -> T:
    """Zavolá Claude a vrátí validovaný objekt `schema`. Při chybě vyhodí RuntimeError.

    user: text, nebo seznam bloků obsahu (text + obrázky).
    model/effort: přepíše nastavení z .env (např. levný Haiku na kontrolu záběrů).
    """
    s = get_settings()
    model = model or s.claude_model
    client = anthropic.Anthropic(max_retries=4)
    # Při odmítnutí bezpečnostním filtrem API samo zkusí doporučený záložní model (Haiku tohle nemá).
    fallback = {} if "haiku" in model else {
        "extra_headers": {"anthropic-beta": "server-side-fallback-2026-07-01"},
        "extra_body": {"fallbacks": "default"}}
    try:
        # Streaming: dlouhý vstup/výstup by u ne-streamovaného požadavku mohl narazit na timeout.
        with client.messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=schema,
            output_config={"effort": effort or s.claude_effort},
            **fallback,
        ) as stream:
            resp = stream.get_final_message()
            request_id = stream.request_id
    except anthropic.BadRequestError as e:
        raise RuntimeError(f"Claude odmítl požadavek (400): {e.message}") from e
    except anthropic.AuthenticationError as e:
        raise RuntimeError("Neplatný nebo chybějící ANTHROPIC_API_KEY") from e

    if resp.stop_reason == "refusal":
        cat = resp.stop_details.category if resp.stop_details else None
        raise RuntimeError(f"Claude odmítl požadavek '{label}' (kategorie: {cat})")
    parsed = getattr(resp, "parsed_output", None)
    if resp.stop_reason == "max_tokens" or parsed is None:
        raise RuntimeError(f"Claude nevrátil platný výsledek (stop_reason={resp.stop_reason})")
    u = resp.usage
    price_in, price_out = PRICES.get(resp.model, (0.0, 0.0))
    cost = (u.input_tokens * price_in + u.output_tokens * price_out) / 1e6
    log.info("Claude %s | model %s | vstup %d tok, výstup %d tok | ≈ %.3f $ (request %s)",
             label, resp.model, u.input_tokens, u.output_tokens, cost, request_id)
    from clipper import costs
    costs.record("claude", cost, u.input_tokens + u.output_tokens, "tok", note=f"{label} ({resp.model})")
    return parsed
