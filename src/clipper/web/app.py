"""Webový panel clipperu: přehled (vysílací plán), schvalování, plán, zdroje, náklady.

Přístup jen přes Tailscale (port je v docker-compose navázaný na 127.0.0.1), proto bez přihlašování.
Všechny akce jdou přes stejné funkce jako Telegram a CLI (pipeline.decide, reset_video, retry_post).
"""

from __future__ import annotations

import json
import subprocess
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from clipper import costs, experiments, pipeline
from clipper.config import ClientConfig, get_settings, load_clients
from clipper.db import (Clip, ClipKind, ClipStatus, Post, PostStatus, Video, VideoStatus, kv_get, select,
                        session, utcnow)

HERE = Path(__file__).parent
PRAGUE = ZoneInfo("Europe/Prague")
DAYS_CS = ["po", "út", "st", "čt", "pá", "so", "ne"]
NEUTRAL = "#9AA1AD"

app = FastAPI(title="clipper", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


# ---------------------------------------------------------------- pomocné

def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def prague(dt: datetime | None, fmt: str = "%H:%M") -> str:
    return _utc(dt).astimezone(PRAGUE).strftime(fmt) if dt else ""


def ago(dt: datetime | None) -> str:
    if not dt:
        return "nikdy"
    s = (utcnow() - _utc(dt)).total_seconds()
    if s < 90:
        return "teď"
    if s < 3600:
        return f"před\u00a0{int(s // 60)}\u00a0min"
    if s < 86400:
        return f"před\u00a0{int(s // 3600)}\u00a0h"
    return f"před\u00a0{int(s // 86400)}\u00a0d"


templates.env.filters["prague"] = prague
templates.env.filters["ago"] = ago
templates.env.filters["tz"] = ZoneInfo
templates.env.globals["money"] = costs.money
templates.env.globals["DAYS_CS"] = DAYS_CS
templates.env.globals["exp_label"] = experiments.label
templates.env.globals["EXPERIMENTS"] = experiments.EXPERIMENTS
templates.env.globals["CLIP_STATUS"] = {
    "planned": "Naplánováno", "rendered": "Vyrobeno", "awaiting_approval": "Čeká na schválení",
    "approved": "Schváleno", "scheduled": "Ve vysílacím plánu", "published": "Publikováno",
    "rejected": "Zahozeno", "failed": "Selhalo"}
templates.env.globals["VIDEO_STATUS"] = {
    "discovered": "Ve frontě", "transcribed": "Přepsáno", "selected": "Scénáře hotové", "done": "Hotovo",
    "skipped": "Přeskočeno", "failed": "Selhalo"}


@dataclass
class Channel:
    key: str
    name: str
    color: str
    cfg: ClientConfig


def channels() -> list[Channel]:
    """Kanály, které panel ukazuje: explainer kanály (v pořadí konfigurace) + kdokoli s čekajícími klipy."""
    out = []
    with session() as s:
        waiting = {v.client for c, v in s.exec(select(Clip, Video).join(Video).where(
            Clip.status == ClipStatus.AWAITING_APPROVAL))}
    for key, cfg in load_clients().items():
        if cfg.mode == "explainer" or key in waiting:
            out.append(Channel(key, cfg.display_name or key, cfg.color or NEUTRAL, cfg))
    return out


PLATFORMS = {"youtube": "YouTube", "instagram": "Instagram", "tiktok": "TikTok", "facebook": "Facebook",
             "x": "X", "threads": "Threads", "linkedin": "LinkedIn", "pinterest": "Pinterest"}


def post_links(p: Post, clip: Clip | None = None) -> list[dict]:
    """Výsledek uploadu po sítích: [{name, url, ok, error}] z odpovědi Upload-Postu."""
    try:
        data = json.loads(p.response or "{}")
    except ValueError:
        return []
    long = bool(clip and clip.kind == ClipKind.LONGFORM)
    out = []
    for r in data.get("results") or []:
        if r.get("skipped"):
            continue
        plat = r.get("platform") or "?"
        ok = r.get("success") is not False
        out.append({"name": PLATFORMS.get(plat, plat.capitalize()), "url": pipeline._post_link(r, long) if ok else "",
                    "ok": ok, "error": "" if ok else str(r.get("error") or r.get("message") or "selhalo")[:200]})
    if not out and data.get("youtube"):  # ručně zapsané ID
        out.append({"name": "YouTube", "url": f"https://youtube.com/shorts/{data['youtube']}", "ok": True, "error": ""})
    return out


def worker_state() -> dict:
    raw = kv_get("worker_heartbeat")
    last = datetime.fromisoformat(raw) if raw else None
    alive = bool(last) and (utcnow() - _utc(last)) < timedelta(minutes=3)
    return {"alive": alive, "last": last}


# ---------------------------------------------------------------- vysílací plán

@dataclass
class Cell:
    time_local: str
    time_prague: str
    at: datetime
    state: str  # published | uploading | scheduled | failed | empty | past
    clip: Clip | None = None
    post: Post | None = None
    links: list[dict] = field(default_factory=list)  # po sítích (jen u publikovaných)
    hint: bool = False  # v tomto (nejbližším volném) slotu ukázat, kolik čeká na schválení


@dataclass
class RundownRow:
    channel: Channel
    cells: list[Cell] = field(default_factory=list)
    now_index: int | None = None  # buňka, před kterou vede čára „teď“
    waiting: int = 0
    publish_on: bool = True

    def at(self, when: datetime) -> Cell | None:
        return next((c for c in self.cells if c.at == when), None)


def columns(rows: list[RundownRow]) -> list[dict]:
    """Společná časová osa všech kanálů (sloty seřazené podle skutečného času).

    U slotů, které v Praze padnou až na další den, se doplní den (např. „čt“) a první z nich
    dostane dělicí čáru půlnoci – provozovatel myslí v pražském čase.
    """
    times = sorted({c.at for r in rows for c in r.cells})
    out, first_day, seen_new = [], None, False
    for at in times:
        local = at.astimezone(PRAGUE)
        first_day = first_day or local.date()
        newday = local.date() != first_day
        out.append({"at": at, "newday": newday, "divider": newday and not seen_new,
                    "day": DAYS_CS[local.weekday()]})
        seen_new = seen_new or newday
    return out


def rundown(day_offset: int = 0) -> list[RundownRow]:
    now = utcnow()
    rows = []
    with session() as s:
        for ch in channels():
            pub = ch.cfg.publish
            tz = ZoneInfo(pub.timezone)
            day = (now.astimezone(tz) + timedelta(days=day_offset)).date()
            start = datetime.combine(day, time(0), tzinfo=tz).astimezone(UTC)
            end = start + timedelta(days=1)
            posts = list(s.exec(select(Post).where(Post.client == ch.key, Post.scheduled_at >= start,
                                                   Post.scheduled_at < end).order_by(Post.scheduled_at)))
            by_time: dict[str, Post] = {}
            for p in posts:
                by_time.setdefault(_utc(p.scheduled_at).astimezone(tz).strftime("%H:%M"), p)
            times = sorted(set(pub.slots) | set(by_time))
            row = RundownRow(ch, publish_on=pub.enabled)
            row.waiting = len(list(s.exec(select(Clip.id).join(Video).where(
                Video.client == ch.key, Clip.status == ClipStatus.AWAITING_APPROVAL))))
            for t in times:
                at = datetime.combine(day, time.fromisoformat(t), tzinfo=tz).astimezone(UTC)
                p = by_time.get(t)
                cell = Cell(t, at.astimezone(PRAGUE).strftime("%H:%M"), at, "past" if at < now else "empty")
                if p:
                    cell.post, cell.clip = p, s.get(Clip, p.clip_id)
                    cell.state = {PostStatus.PUBLISHED: "published", PostStatus.UPLOADING: "uploading",
                                  PostStatus.FAILED: "failed"}.get(p.status, "scheduled")
                    cell.links = post_links(p, cell.clip) if p.status == PostStatus.PUBLISHED else []
                elif cell.state == "empty" and not pub.enabled:
                    cell.state = "off"
                row.cells.append(cell)
            first_free = next((c for c in row.cells if c.state == "empty"), None)
            if first_free:
                first_free.hint = True
            if day_offset == 0:
                row.now_index = next((i for i, c in enumerate(row.cells) if c.at > now), len(row.cells))
            rows.append(row)
    return rows


def day_label(offset: int, short: bool = False) -> str:
    d = (datetime.now(PRAGUE) + timedelta(days=offset)).date()
    name = ["Dnes", "Zítra", "Pozítří"][offset] if offset < 3 else DAYS_CS[d.weekday()]
    return name if short else f"{name} · {DAYS_CS[d.weekday()]} {d.day}. {d.month}."


# ---------------------------------------------------------------- data stránek

def awaiting(client: str | None = None) -> list[tuple[Clip, Video, Channel]]:
    chans = {c.key: c for c in channels()}
    q = select(Clip, Video).join(Video).where(Clip.status == ClipStatus.AWAITING_APPROVAL)
    if client:
        q = q.where(Video.client == client)
    with session() as s:
        items = list(s.exec(q.order_by(Clip.created_at, Clip.idx)))
    return [(c, v, chans.get(v.client) or Channel(v.client, v.client, NEUTRAL, None)) for c, v in items]


LONG_KIND = {"wiki": "Wikipedie", "comp": "Týdenní kompilace"}


def longforms(limit: int = 6) -> dict:
    """Dlouhá videa (16:9): poslední/naplánovaná s jejich stavem a kdy vznikne další."""
    from clipper.explainer.longform import _week_id

    chans = {c.key: c for c in channels()}
    since = utcnow() - timedelta(days=30)
    items = []
    with session() as s:
        rows = list(s.exec(select(Clip, Video).join(Video).where(
            Clip.kind == ClipKind.LONGFORM, Clip.created_at >= since,
            Clip.status.not_in([ClipStatus.REJECTED, ClipStatus.PLANNED])).order_by(Clip.created_at.desc())))
        for c, v in rows[:limit]:
            post = s.exec(select(Post).where(Post.clip_id == c.id).order_by(Post.id.desc())).first()
            items.append({"clip": c, "channel": chans.get(v.client) or Channel(v.client, v.client, NEUTRAL, None),
                          "kind": LONG_KIND.get(v.id.split(":")[0], "Long-form"), "post": post,
                          "links": post_links(post, c) if post and post.status == PostStatus.PUBLISHED else []})
        upcoming = []
        now = datetime.now(PRAGUE)
        for ch in channels():
            ex = ch.cfg.explainer
            if ch.cfg.mode != "explainer":
                continue
            plans = []  # (dny v týdnu, čas výroby, poslední pokus dne, druh, hotovo dnes?)
            if ex.wiki.enabled:
                plans.append((set(ex.wiki.weekdays), time(7, 0), time(13, 0), "Wikipedie",
                              kv_get(f"wiki_last:{ch.key}") == utcnow().date().isoformat()))
            if ex.longform.enabled:
                plans.append(({ex.longform.weekday}, time(7, 30), time(13, 30), "Týdenní kompilace",
                              s.get(Video, _week_id(ch.cfg)) is not None))
            for days, at, last, label, done_today in plans:
                for d in range(8):
                    day = now.date() + timedelta(days=d)
                    if day.weekday() not in days:
                        continue
                    if d == 0 and (done_today or now.time() > last):
                        continue
                    upcoming.append({"channel": ch, "kind": label,
                                     "at": datetime.combine(day, at, tzinfo=PRAGUE)})
                    break
    upcoming.sort(key=lambda u: u["at"])
    return {"videos": items, "upcoming": upcoming}


def alerts() -> list[dict]:
    out = []
    w = worker_state()
    if not w["alive"]:
        seen = (f"Poslední signál poslal {ago(w['last'])}." if w["last"]
                else "Worker zatím neposlal žádný signál.")
        out.append({"level": "fail", "title": "Worker neběží", "text": f"{seen} Na serveru zkontroluj",
                    "code": ["docker compose ps", "docker compose logs"]})
    since = utcnow() - timedelta(days=14)
    with session() as s:
        for v in s.exec(select(Video).where(Video.error != "", Video.updated_at >= since,
                                            Video.status.not_in([VideoStatus.DONE, VideoStatus.SKIPPED]))):
            level = "fail" if v.status == VideoStatus.FAILED else "wait"
            label = "Zpracování selhalo" if level == "fail" else f"Zpracování se opakuje ({v.attempts}×)"
            out.append({"level": level, "title": label, "text": f"{v.title or v.id}: {v.error[:180]}",
                        "href": "/zdroje"})
        for p, c in s.exec(select(Post, Clip).join(Clip, Post.clip_id == Clip.id).where(
                Post.status == PostStatus.FAILED, Post.scheduled_at >= since)):
            out.append({"level": "fail", "title": "Upload selhal", "text": f"{c.title}: {p.error[:180]}",
                        "href": "/plan"})
    cfg = costs.config()
    if cfg.budget_monthly_czk and costs.over_budget():
        out.append({"level": "fail", "title": "Rozpočet překročen",
                    "text": f"Útrata za měsíc přesáhla {cfg.budget_monthly_czk:,.0f} Kč.".replace(",", " "),
                    "href": "/naklady"})
    # chybí obsah: publikace zapnutá, v příštích 24 h volný slot a nic schváleného ani čekajícího
    for row in rundown(0) + rundown(1):
        if not row.publish_on:
            continue
        free = [c for c in row.cells if c.state == "empty" and c.at < utcnow() + timedelta(hours=24)]
        with session() as s:
            ready = len(list(s.exec(select(Clip.id).join(Video).where(
                Video.client == row.channel.key,
                Clip.status.in_([ClipStatus.APPROVED, ClipStatus.AWAITING_APPROVAL])))))
        if free and not ready:
            out.append({"level": "wait", "title": f"{row.channel.name}: chybí obsah",
                        "text": f"V příštích 24 h je {len(free)} volných slotů a nic nečeká na schválení."})
            break
    return out


def source_kind(v: Video) -> str:
    return {"pod": "Podcast", "book": "Kniha", "wiki": "Wikipedie", "comp": "Kompilace", "yt": "YouTube",
            "file": "Soubor"}.get(v.id.split(":", 1)[0], "Odkaz")


# ---------------------------------------------------------------- stránky

def render(request: Request, name: str, **ctx) -> HTMLResponse:
    base = {"request": request, "worker": worker_state(), "now_prague": datetime.now(PRAGUE),
            "waiting_total": len(awaiting()), "nav": name.split(".")[0]}
    return templates.TemplateResponse(request, name, {**base, **ctx})


@app.get("/", response_class=HTMLResponse)
def overview(request: Request, den: int = 0):
    den = max(0, min(den, 2))
    if request.headers.get("HX-Request") and request.headers.get("HX-Target") == "rundown":
        rows = rundown(den)
        return templates.TemplateResponse(request, "_rundown.html", {
            "rows": rows, "cols": columns(rows), "day": den, "day_label": day_label, "now": utcnow()})
    rows = rundown(den)
    return render(request, "overview.html", rows=rows, cols=columns(rows), day=den, day_label=day_label,
                  items=awaiting()[:4], alerts=alerts(), longs=longforms(), now=utcnow())


@app.get("/schvalovani", response_class=HTMLResponse)
def approvals(request: Request, kanal: str | None = None):
    return render(request, "approvals.html", items=awaiting(kanal), channels=channels(), active=kanal)


@app.get("/plan", response_class=HTMLResponse)
def plan(request: Request):
    since = utcnow() - timedelta(days=14)
    chans = {c.key: c for c in channels()}
    with session() as s:
        published = list(s.exec(select(Post, Clip).join(Clip, Post.clip_id == Clip.id).where(
            Post.status == PostStatus.PUBLISHED).order_by(Post.scheduled_at.desc()).limit(30)))
        failed = list(s.exec(select(Post, Clip).join(Clip, Post.clip_id == Clip.id).where(
            Post.status == PostStatus.FAILED, Post.scheduled_at >= since).order_by(Post.scheduled_at.desc())))
    days = [(d, day_label(d), r, columns(r)) for d in range(3) for r in [rundown(d)]]
    hinted: set[str] = set()  # nápověda „N čeká“ jen v nejbližším volném slotu kanálu napříč dny
    for _, _, rows, _ in days:
        for row in rows:
            for c in row.cells:
                if c.hint and row.channel.key in hinted:
                    c.hint = False
                elif c.hint:
                    hinted.add(row.channel.key)
    return render(request, "plan.html", days=days, published=published, failed=failed, chans=chans,
                  post_links=post_links, now=utcnow())


@app.get("/zdroje", response_class=HTMLResponse)
def sources(request: Request):
    chans = {c.key: c for c in channels()}
    with session() as s:
        videos = list(s.exec(select(Video).order_by(Video.created_at.desc()).limit(60)))
        counts = {}
        for c in s.exec(select(Clip).where(Clip.video_id.in_([v.id for v in videos]))):
            counts.setdefault(c.video_id, {}).setdefault(c.status, 0)
            counts[c.video_id][c.status] += 1
    return render(request, "sources.html", videos=videos, counts=counts, chans=chans, kind=source_kind)


@app.get("/experimenty", response_class=HTMLResponse)
def experiments_page(request: Request, nacteno: int | None = None, nasich: int | None = None,
                     bez: int = 0, cerstve: int = 0, chyba: str | None = None):
    chans = {c.key: c for c in channels()}
    return render(request, "experiments.html", reports=experiments.report(), chans=chans,
                  last=experiments.last_import(), min_n=experiments.MIN_N, loaded=nacteno, ours=nasich,
                  no_variant=bez, fresh=cerstve, error=chyba)


@app.post("/experimenty/import")
async def experiments_import(soubor: UploadFile = File(...)):
    data = await soubor.read()
    try:
        res = experiments.import_stats(experiments.parse_export(data, soubor.filename or ""))
    except (ValueError, UnicodeDecodeError, zipfile.BadZipFile) as e:
        return RedirectResponse(f"/experimenty?chyba={quote(str(e)[:200])}", status_code=303)
    return RedirectResponse(f"/experimenty?nacteno={res.total}&nasich={res.matched}&bez={res.no_variant}"
                            f"&cerstve={res.fresh}", status_code=303)


@app.get("/naklady", response_class=HTMLResponse)
def costs_page(request: Request, mesic: str | None = None):
    cfg = costs.config()
    rows = costs.report(mesic)
    order = {c.key: i for i, c in enumerate(channels())}
    ordered = sorted(rows.values(), key=lambda r: (order.get(r.client, 99), r.client))
    chans = {c.key: c for c in channels()}
    total = costs.Row("Celkem")
    for r in ordered:
        for k, v in r.by_service.items():
            total.by_service[k] = total.by_service.get(k, 0) + v
        total.fixed += r.fixed
        total.income += r.income
        total.videos += r.videos
    now = datetime.now(PRAGUE)
    months = [f"{(now.year * 12 + now.month - 1 - i) // 12}-{(now.month - 1 - i) % 12 + 1:02d}" for i in range(6)]
    spent_czk = costs.month_to_date_usd() * cfg.usd_czk
    fixed_total_czk = sum(cfg.fixed_usd(f) for f in cfg.fixed) * cfg.usd_czk
    with_videos = [r for r in ordered if r.videos]
    avg_per_video = (sum(r.total for r in with_videos) / sum(r.videos for r in with_videos)) if with_videos else None
    daily = costs.daily_series(mesic)
    for d in daily:
        d["label"] = f"{d['date'].day}."
    monthly = costs.monthly_series()
    return render(request, "costs.html", rows=ordered, total=total, chans=chans, cfg=cfg, months=months,
                  topups=costs.topup_advice(), fixed_total_czk=fixed_total_czk, bal=costs.balance(),
                  chart_daily=bar_chart(daily, "label"), chart_monthly=bar_chart(monthly, "label"),
                  n_months=len(monthly), avg_per_video=avg_per_video,
                  split_channels=[chans[k].name if k in chans else k for k in costs._channels()],
                  month=mesic or months[0], projection=costs.projection_usd(), spent_czk=spent_czk,
                  services=[("claude", "Claude"), ("openai_tts", "Hlas"), ("elevenlabs", "ElevenLabs"),
                            ("groq", "Groq")])


# ---------------------------------------------------------------- graf nákladů (geometrie pro SVG)

CHART_SERIES = [  # pořadí skládání zdola nahoru; barvy ověřené validátorem palety (tmavý povrch)
    ("claude", "Claude", "#3987e5"),
    ("tts", "Hlas", "#d95926"),
    ("groq", "Groq", "#199e70"),
    ("fixed", "Fixní", "#6b7280"),
]


def _nice_max(v: float) -> float:
    import math
    if v <= 0:
        return 1.0
    exp = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * exp:
            return m * exp
    return 10 * exp


def bar_chart(points: list[dict], label: str, width: int = 960, height: int = 240) -> dict:
    """Skládané sloupce nákladů + dutý sloupec příjmů na jedné ose (Kč)."""
    rate = costs.config().usd_czk if costs.config().currency.upper() == "CZK" else 1.0
    pad_l, pad_r, pad_t, pad_b = 56, 12, 16, 28
    plot_w, plot_h = width - pad_l - pad_r, height - pad_t - pad_b
    totals = [sum(p[k] for k, _, _ in CHART_SERIES) * rate for p in points]
    top = _nice_max(max(totals + [p["income"] * rate for p in points] + [0]))
    n = max(1, len(points))
    slot = plot_w / n
    has_income = any(p["income"] for p in points)
    bw = min(28.0, slot * (0.36 if has_income else 0.6))
    bars = []
    for i, (p, total) in enumerate(zip(points, totals)):
        x0 = pad_l + i * slot + (slot - (bw * 2 + 4 if has_income else bw)) / 2
        y, segs = pad_t + plot_h, []
        for key, name, color in CHART_SERIES:
            v = p[key] * rate
            h = v / top * plot_h
            if h >= 0.5:
                segs.append({"x": x0, "y": y - h, "w": bw, "h": max(h - 2, 0.8), "color": color, "name": name,
                             "value": v})  # 2px mezera mezi segmenty
                y -= h
        if segs:
            segs[-1]["top"] = True
        inc = p["income"] * rate
        bars.append({"label": p[label], "x_mid": pad_l + i * slot + slot / 2, "segs": segs, "total": total,
                     "total_y": y, "income": inc, "income_x": x0 + bw + 4,
                     "income_y": pad_t + plot_h - inc / top * plot_h, "income_h": inc / top * plot_h, "bw": bw})
    ticks = [{"y": pad_t + plot_h - f * plot_h, "value": top * f} for f in (0, 0.25, 0.5, 0.75, 1)]
    every = max(1, round(n / 12))  # popisky osy x jen u každého k-tého sloupce, ať se nepřekrývají
    return {"w": width, "h": height, "pad_l": pad_l, "plot_r": width - pad_r, "base": pad_t + plot_h,
            "bars": bars, "ticks": ticks, "every": every, "has_income": has_income,
            "unit": "Kč" if rate != 1.0 else "$", "series": CHART_SERIES}


# ---------------------------------------------------------------- média

def _clip_file(clip_id: int) -> Path:
    with session() as s:
        c = s.get(Clip, clip_id)
    if not c or not c.file_path:
        raise HTTPException(404)
    p = Path(c.file_path)
    if not p.is_absolute():
        p = Path.cwd() / p
    p = p.resolve()
    data = get_settings().data_dir.resolve()
    if data not in p.parents or not p.exists():  # jen soubory z data/
        raise HTTPException(404)
    return p


@app.get("/media/{clip_id}")
def media(clip_id: int):
    # no-cache: prohlížeč se vždy zeptá (ETag) → po remix-audio / přerenderování hned nová verze
    return FileResponse(_clip_file(clip_id), media_type="video/mp4", headers={"Cache-Control": "no-cache"})


@app.get("/thumb/{clip_id}")
def thumb(clip_id: int):
    src = _clip_file(clip_id)
    with session() as s:
        custom = (s.get(Clip, clip_id).payload or {}).get("thumbnail")
    if custom and Path(custom).exists() and Path(custom).resolve().parent == src.parent:
        return FileResponse(custom, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})
    out = get_settings().data_dir / "thumbs" / f"{clip_id}.jpg"
    if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1.5", "-i", str(src), "-frames:v", "1",
                        "-vf", "scale=360:-2", "-q:v", "4", str(out)], check=False)
    if not out.exists():
        raise HTTPException(404)
    return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


# ---------------------------------------------------------------- akce

def _back(request: Request, fallback: str) -> RedirectResponse:
    return RedirectResponse(request.headers.get("referer") or fallback, status_code=303)


@app.post("/klipy/{clip_id}/rozhodnuti", response_class=HTMLResponse)
def decide(request: Request, clip_id: int, rozhodnuti: str = Form(...)):
    try:
        c = pipeline.decide(clip_id, rozhodnuti == "schvalit")
    except KeyError:
        raise HTTPException(404) from None
    if not request.headers.get("HX-Request"):
        return _back(request, "/schvalovani")
    with session() as s:
        v = s.get(Video, c.video_id)
    ch = next((x for x in channels() if x.key == v.client), Channel(v.client, v.client, NEUTRAL, None))
    return templates.TemplateResponse(request, "_decided.html", {"clip": c, "channel": ch})


@app.post("/schvalovani/vse", response_class=HTMLResponse)
def approve_all(request: Request, kanal: str = Form(...)):
    for c, _, _ in awaiting(kanal):
        pipeline.decide(c.id, True)
    return RedirectResponse(f"/schvalovani?kanal={kanal}", status_code=303)


@app.post("/posty/{post_id}/znovu")
def retry_post(request: Request, post_id: int):
    try:
        pipeline.retry_post(post_id)
    except KeyError:
        raise HTTPException(404) from None
    return _back(request, "/plan")


@app.post("/zdroje/znovu")
def retry_video(request: Request, video_id: str = Form(...), krok: str = Form("auto")):
    if krok not in ("auto", "transcribe", "select", "render"):
        raise HTTPException(400)
    try:
        pipeline.reset_video(video_id, krok)
    except KeyError:
        raise HTTPException(404) from None
    return _back(request, "/zdroje")


@app.post("/naklady/prijem")
def add_income(request: Request, castka: float = Form(...), kanal: str = Form(...), mena: str = Form("CZK"),
               poznamka: str = Form("")):
    if castka <= 0:
        raise HTTPException(400, "Částka musí být kladná")
    usd = castka / costs.config().usd_czk if mena.upper() == "CZK" else castka
    costs.record("income", usd, castka, mena.upper(), note=poznamka, client=kanal, ref="")
    return RedirectResponse("/naklady", status_code=303)
