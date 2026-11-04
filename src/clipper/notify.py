"""Telegram: oznámení o klipech/chybách a schvalování klipů tlačítky ✅/❌.

Bezpečnost: URL Bot API obsahuje token, proto se chyby httpx nikdy nevypisují přímo
(jejich text obsahuje celou URL) – jen stavový kód a popis od Telegramu.
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
from pathlib import Path

import httpx

from clipper.config import get_settings

log = logging.getLogger(__name__)

PREVIEW_LIMIT = 45 * 1024 * 1024  # Bot API přijme max. 50 MB


class TelegramError(RuntimeError):
    pass


def _api(method: str) -> str | None:
    tok = get_settings().telegram_bot_token
    return f"https://api.telegram.org/bot{tok}/{method}" if tok else None


def _call(method: str, *, data: dict | None = None, params: dict | None = None, files: dict | None = None,
          timeout: float = 30) -> dict:
    """Volání Bot API; chyby bez URL (tokenu)."""
    url = _api(method)
    try:
        if data is None and files is None:
            r = httpx.get(url, params=params, timeout=timeout)
        else:
            r = httpx.post(url, data=data, files=files, timeout=timeout)
    except httpx.HTTPError as e:
        raise TelegramError(f"Telegram {method}: {type(e).__name__}") from None
    if r.status_code >= 400:
        try:
            desc = r.json().get("description", "")
        except ValueError:
            desc = r.text[:200]
        raise TelegramError(f"Telegram {method} {r.status_code}: {desc}")
    return r.json()


def send(text: str) -> None:
    chat = get_settings().telegram_chat_id
    if not _api("sendMessage") or not chat:
        log.info("[notify] %s", text)
        return
    try:
        _call("sendMessage", data={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "true"})
    except TelegramError as e:
        log.warning("%s", e)


def _preview(video: Path, out: Path) -> Path:
    """Menší náhled pro Telegram (540p): rychlé odeslání a pod limitem velikosti."""
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vf", "scale=540:-2", "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "28", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
                    str(out)], check=True)
    return out


def send_for_approval(clip_id: int, video: Path, caption: str) -> dict | None:
    """Pošle klip s tlačítky. Vrací {chat_id, message_id, caption} (pro pozdější úpravy zprávy),
    nebo None, když Telegram není nastaven nebo odeslání selhalo."""
    chat = get_settings().telegram_chat_id
    if not _api("sendVideo") or not chat:
        return None
    markup = ('{"inline_keyboard":[[{"text":"✅ Publikovat","callback_data":"approve:%d"},'
              '{"text":"❌ Zahodit","callback_data":"reject:%d"}]]}' % (clip_id, clip_id))
    try:
        with tempfile.TemporaryDirectory() as tmp:
            src = video if video.stat().st_size <= PREVIEW_LIMIT else _preview(video, Path(tmp) / video.name)
            with src.open("rb") as f:
                res = _call("sendVideo", data={"chat_id": chat, "caption": caption[:1000], "reply_markup": markup,
                                         "supports_streaming": "true"},
                      files={"video": (src.name, f, "video/mp4")}, timeout=300)
    except (TelegramError, subprocess.CalledProcessError, OSError) as e:
        log.warning("Odeslání klipu #%s ke schválení selhalo: %s (schválit jde i: clipper approve %s)",
                    clip_id, e, clip_id)
        return None
    msg = res.get("result", {})
    return {"chat_id": msg.get("chat", {}).get("id", chat), "message_id": msg.get("message_id"),
            "caption": caption[:1000]}


def send_photo(photo: Path, caption: str = "") -> None:
    chat = get_settings().telegram_chat_id
    if not _api("sendPhoto") or not chat:
        return
    try:
        with photo.open("rb") as f:
            _call("sendPhoto", data={"chat_id": chat, "caption": caption[:1000]},
                  files={"photo": (photo.name, f, "image/jpeg")}, timeout=60)
    except (TelegramError, OSError) as e:
        log.warning("Odeslání fotky selhalo: %s", e)


def update_status(tg: dict | None, line: str) -> None:
    """Upraví zprávu se schvalovaným klipem: pod původní popisek dá aktuální stav, tlačítka zmizí."""
    if not tg or not tg.get("message_id") or not _api("editMessageCaption"):
        return
    try:
        _call("editMessageCaption", data={
            "chat_id": tg["chat_id"], "message_id": tg["message_id"],
            "caption": f"{tg.get('caption', '')}\n\n{line}"[:1024],
            "reply_markup": '{"inline_keyboard":[]}'})
    except TelegramError as e:
        if "message is not modified" not in str(e):
            log.warning("%s", e)


def poll_decisions(offset: int) -> tuple[list[tuple[str, int, dict]], int]:
    """Načte stisknutá tlačítka. Vrací ([(akce, clip_id, zpráva)], nový offset)."""
    if not _api("getUpdates"):
        return [], offset
    res = _call("getUpdates", params={"offset": offset, "timeout": 0, "allowed_updates": '["callback_query"]'})
    out: list[tuple[str, int, dict]] = []
    chat = str(get_settings().telegram_chat_id)
    for upd in res.get("result", []):
        offset = max(offset, upd["update_id"] + 1)
        cq = upd.get("callback_query")
        if not cq or str(cq.get("message", {}).get("chat", {}).get("id")) != chat:
            continue  # tlačítka bereme jen z nastaveného chatu
        action, _, cid = (cq.get("data") or "").partition(":")
        if action in ("approve", "reject") and cid.isdigit():
            m = cq.get("message", {})
            out.append((action, int(cid), {"chat_id": m.get("chat", {}).get("id"),
                                           "message_id": m.get("message_id"), "caption": m.get("caption", "")}))
            try:
                _call("answerCallbackQuery", data={"callback_query_id": cq["id"],
                                                   "text": "Schváleno" if action == "approve" else "Zahozeno"})
            except TelegramError as e:
                log.warning("%s", e)
    return out, offset
