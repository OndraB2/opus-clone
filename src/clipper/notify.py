"""Telegram: oznámení o klipech/chybách a schvalování klipů tlačítky ✅/❌."""

from __future__ import annotations

import logging
from pathlib import Path

import httpx

from clipper.config import get_settings

log = logging.getLogger(__name__)


def _api(method: str) -> str | None:
    tok = get_settings().telegram_bot_token
    return f"https://api.telegram.org/bot{tok}/{method}" if tok else None


def send(text: str) -> None:
    url, chat = _api("sendMessage"), get_settings().telegram_chat_id
    if not url or not chat:
        log.info("[notify] %s", text)
        return
    try:
        httpx.post(url, data={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "true"},
                   timeout=30).raise_for_status()
    except httpx.HTTPError as e:
        log.warning("Telegram selhal: %s", e)


def send_for_approval(clip_id: int, video: Path, caption: str) -> bool:
    """Pošle klip s tlačítky. Vrací False, když Telegram není nastaven."""
    url, chat = _api("sendVideo"), get_settings().telegram_chat_id
    if not url or not chat:
        return False
    markup = ('{"inline_keyboard":[[{"text":"✅ Publikovat","callback_data":"approve:%d"},'
              '{"text":"❌ Zahodit","callback_data":"reject:%d"}]]}' % (clip_id, clip_id))
    with video.open("rb") as f:
        r = httpx.post(url, data={"chat_id": chat, "caption": caption[:1000], "reply_markup": markup,
                                  "supports_streaming": "true"},
                       files={"video": (video.name, f, "video/mp4")}, timeout=300)
    r.raise_for_status()
    return True


def poll_decisions(offset: int) -> tuple[list[tuple[str, int]], int]:
    """Načte stisknutá tlačítka. Vrací ([(akce, clip_id)], nový offset)."""
    url = _api("getUpdates")
    if not url:
        return [], offset
    r = httpx.get(url, params={"offset": offset, "timeout": 0, "allowed_updates": '["callback_query"]'},
                  timeout=30)
    r.raise_for_status()
    out: list[tuple[str, int]] = []
    chat = str(get_settings().telegram_chat_id)
    for upd in r.json().get("result", []):
        offset = max(offset, upd["update_id"] + 1)
        cq = upd.get("callback_query")
        if not cq or str(cq.get("message", {}).get("chat", {}).get("id")) != chat:
            continue  # tlačítka bereme jen z nastaveného chatu
        action, _, cid = (cq.get("data") or "").partition(":")
        if action in ("approve", "reject") and cid.isdigit():
            out.append((action, int(cid)))
            httpx.post(_api("answerCallbackQuery"),
                       data={"callback_query_id": cq["id"],
                             "text": "Schváleno" if action == "approve" else "Zahozeno"}, timeout=30)
    return out, offset
