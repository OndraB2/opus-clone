"""Evidence nákladů a příjmů: každé placené volání API se zapíše do DB, fixní náklady z config/costs.yaml.

- Proměnné náklady (Claude, OpenAI TTS, ElevenLabs, Groq) se zapisují automaticky; kanál a zdroj
  se berou z kontextu (`with costs.context(client, ref): ...`), který nastavuje pipeline.
- Fixní měsíční náklady (Upload-Post, server…) se rozpočítávají podle dnů a dělí mezi kanály.
- Ceny jsou odhady z ceníků; skutečnost je ve fakturách poskytovatelů (kontrola 1× měsíčně).
"""

from __future__ import annotations

import calendar
import contextvars
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field as PField
from sqlmodel import Field, SQLModel

from clipper.db import select, session, utcnow

log = logging.getLogger(__name__)

_client: contextvars.ContextVar[str] = contextvars.ContextVar("cost_client", default="")
_ref: contextvars.ContextVar[str] = contextvars.ContextVar("cost_ref", default="")


class Cost(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=utcnow, index=True)
    client: str = Field(default="", index=True)
    service: str = Field(index=True)  # claude | openai_tts | elevenlabs | groq | income
    amount_usd: float  # u příjmů kladná částka příjmu
    quantity: float = 0
    unit: str = ""  # tok / min / s / chars
    ref: str = ""  # id videa / epizody
    note: str = ""


# ---------------------------------------------------------------- konfigurace (config/costs.yaml)

class FixedCost(BaseModel):
    name: str
    czk: float = 0
    usd: float = 0


class Prices(BaseModel):
    openai_tts_usd_per_min: float = 0.015  # gpt-4o-mini-tts (odhad)
    elevenlabs_usd_per_1k_chars: float = 0.20  # podle tarifu (Pro ≈ 0,20 $, Creator ≈ 0,22 $)
    groq_usd_per_hour: dict[str, float] = PField(default_factory=lambda: {
        "whisper-large-v3": 0.111, "whisper-large-v3-turbo": 0.04})


class TopupConfig(BaseModel):
    weeks: float = 6  # na kolik týdnů provozu dobíjet
    min_usd: float = 5  # minimální dobití (Anthropic i OpenAI berou od 5 $)
    # odhad měsíční spotřeby v $, dokud není aspoň 7 dní skutečných dat
    estimates: dict[str, float] = PField(default_factory=lambda: {"claude": 20, "openai_tts": 6, "groq": 5})


class CostsConfig(BaseModel):
    usd_czk: float = 23.0  # kurz pro přepočet
    currency: str = "CZK"  # měna přehledů: CZK | USD
    budget_monthly_czk: float = 0  # 0 = bez limitu
    pause_on_budget: bool = False  # po překročení rozpočtu zastavit výrobu nových videí
    channels: list[str] = PField(default_factory=list)  # mezi které kanály dělit fixní náklady; prázdné = všechny explainer
    start_date: date | None = None  # od kdy platíš fixní náklady (RRRR-MM-DD); prázdné = od 1. dne měsíce
    fixed: list[FixedCost] = PField(default_factory=list)
    prices: Prices = PField(default_factory=Prices)
    topup: TopupConfig = PField(default_factory=TopupConfig)

    def fixed_usd(self, f: FixedCost) -> float:
        return f.usd or f.czk / self.usd_czk


@lru_cache
def config() -> CostsConfig:
    from clipper.config import get_settings

    path = get_settings().clients_dir.parent / "costs.yaml"
    data = yaml.safe_load(path.read_text()) if path.exists() else {}
    return CostsConfig.model_validate(data or {})


# ---------------------------------------------------------------- zápis

@contextmanager
def context(client: str, ref: str = ""):
    """Všechny náklady uvnitř bloku se připíšou kanálu `client` (a zdroji `ref`)."""
    t1, t2 = _client.set(client), _ref.set(ref)
    try:
        yield
    finally:
        _client.reset(t1)
        _ref.reset(t2)


def record(service: str, amount_usd: float, quantity: float = 0, unit: str = "", note: str = "",
           client: str | None = None, ref: str | None = None) -> None:
    """Zapíše náklad. Chyba zápisu nesmí shodit výrobu videa – jen se zaloguje."""
    try:
        with session() as s:
            s.add(Cost(client=client if client is not None else _client.get(),
                       ref=ref if ref is not None else _ref.get(), service=service,
                       amount_usd=round(amount_usd, 6), quantity=quantity, unit=unit, note=note[:200]))
            s.commit()
    except Exception:  # noqa: BLE001
        log.exception("Zápis nákladu se nepovedl")


def tts_cost(provider: str, chars: int, minutes: float) -> float:
    p = config().prices
    if provider == "openai":
        return minutes * p.openai_tts_usd_per_min
    if provider == "elevenlabs":
        return chars / 1000 * p.elevenlabs_usd_per_1k_chars
    return 0.0  # piper = zdarma


def groq_cost(model: str, seconds: float) -> float:
    rate = config().prices.groq_usd_per_hour.get(model, 0.111)
    return max(seconds, 10) / 3600 * rate  # Groq účtuje min. 10 s na požadavek


# ---------------------------------------------------------------- přehledy

@dataclass
class Row:
    client: str
    by_service: dict[str, float] = field(default_factory=dict)
    fixed: float = 0
    income: float = 0
    videos: int = 0

    @property
    def variable(self) -> float:
        return sum(self.by_service.values())

    @property
    def total(self) -> float:
        return self.variable + self.fixed


def _month_bounds(month: str | None) -> tuple[datetime, datetime, float]:
    """(začátek, konec, podíl měsíce, který už uplynul – pro rozpočítání fixních nákladů)."""
    now = utcnow()
    if month:
        y, m = map(int, month.split("-"))
    else:
        y, m = now.year, now.month
    start = datetime(y, m, 1, tzinfo=UTC)
    days = calendar.monthrange(y, m)[1]
    end = start + timedelta(days=days)
    elapsed = min(1.0, max(0.0, (now - start).total_seconds() / (days * 86400)))
    return start, end, elapsed


def _channels() -> list[str]:
    cfg = config()
    if cfg.channels:
        return cfg.channels
    from clipper.config import load_clients

    return [n for n, c in load_clients().items() if c.mode == "explainer"] or ["(bez kanálu)"]


def report(month: str | None = None, since: datetime | None = None) -> dict[str, Row]:
    """Náklady po kanálech za měsíc (nebo od `since`). Fixní náklady poměrně podle uplynulých dnů."""
    from clipper.db import Clip, Video

    start, end, elapsed = _month_bounds(month)
    if since:
        start, elapsed = since, (utcnow() - since).total_seconds() / (30 * 86400)
    rows: dict[str, Row] = {}
    with session() as s:
        for c in s.exec(select(Cost).where(Cost.created_at >= start, Cost.created_at < end)):
            r = rows.setdefault(c.client or "(ostatní)", Row(c.client or "(ostatní)"))
            if c.service == "income":
                r.income += c.amount_usd
            else:
                r.by_service[c.service] = r.by_service.get(c.service, 0) + c.amount_usd
        from clipper.db import ClipStatus
        channels = _channels()
        for clip, video in s.exec(select(Clip, Video).join(Video).where(
                Clip.created_at >= start, Clip.created_at < end,
                Clip.status.not_in([ClipStatus.PLANNED, ClipStatus.FAILED]))):
            if video.client in channels:  # testovací klienti (demo) se do počtu videí nepočítají
                rows.setdefault(video.client, Row(video.client)).videos += 1
    cfg = config()
    monthly_fixed = sum(cfg.fixed_usd(f) for f in cfg.fixed)
    if not since:
        elapsed = _fixed_fraction(start, end)
    for ch in channels:
        rows.setdefault(ch, Row(ch)).fixed += monthly_fixed * elapsed / len(channels)
    return {k: r for k, r in rows.items() if k in channels or r.total or r.income}


def _start() -> datetime | None:
    sd = config().start_date
    return datetime.combine(sd, datetime.min.time(), tzinfo=UTC) if sd else None


def _fixed_fraction(start: datetime, end: datetime) -> float:
    """Podíl měsíčních fixních nákladů za období [start, end) do dneška, od začátku provozu."""
    begin = max(start, _start() or start)
    stop = min(end, utcnow())
    if stop <= begin:
        return 0.0
    return (stop - begin).total_seconds() / (end - start).total_seconds()


MONTHS_CS = ["led", "úno", "bře", "dub", "kvě", "čvn", "čvc", "srp", "zář", "říj", "lis", "pro"]
SERIES = ["claude", "tts", "groq", "fixed"]  # pořadí skládání ve sloupci (fixní nahoře)


def _bucket(service: str) -> str:
    return "tts" if service in ("openai_tts", "elevenlabs") else service


def daily_series(month: str | None = None) -> list[dict]:
    """Náklady po dnech v měsíci (do dneška): Claude, hlas, Groq, fixní (denní podíl) + příjmy."""
    start, end, _ = _month_bounds(month)
    days = (end - start).days
    fixed_day = sum(config().fixed_usd(f) for f in config().fixed) / days
    first = _start()
    out = [{"date": start + timedelta(days=i), **{k: 0.0 for k in SERIES}, "income": 0.0} for i in range(days)]
    with session() as s:
        for c in s.exec(select(Cost).where(Cost.created_at >= start, Cost.created_at < end)):
            ts = c.created_at if c.created_at.tzinfo else c.created_at.replace(tzinfo=UTC)
            d = out[(ts - start).days]
            key = _bucket(c.service)
            if key == "income":
                d["income"] += c.amount_usd
            elif key in d:
                d[key] += c.amount_usd
    today = utcnow()
    for d in out:
        day_end = d["date"] + timedelta(days=1)
        begin = max(d["date"], first) if first else d["date"]
        stop = min(day_end, today)
        if stop > begin:  # dnešek jen poměrně (stejně jako v tabulce)
            d["fixed"] = fixed_day * (stop - begin).total_seconds() / 86400
    return out  # celý měsíc; budoucí dny jsou prázdné (osa zůstane stejná)


def monthly_series(n: int = 12) -> list[dict]:
    """Posledních n měsíců od začátku provozu: součty služeb, fixní (poměrně), příjmy."""
    now = utcnow()
    out = []
    first = _start()
    with session() as s:
        oldest = s.exec(select(Cost.created_at).order_by(Cost.created_at)).first()
    if oldest and oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=UTC)
    origin = min(x for x in [first, oldest, now] if x)
    for i in range(n - 1, -1, -1):
        y, m = divmod(now.year * 12 + now.month - 1 - i, 12)
        start = datetime(y, m + 1, 1, tzinfo=UTC)
        ny, nm = divmod(y * 12 + m + 1, 12)
        if datetime(ny, nm + 1, 1, tzinfo=UTC) <= origin:  # měsíc před začátkem provozu
            continue
        rows = report(f"{y}-{m + 1:02d}")
        point = {"label": f"{MONTHS_CS[m]} {str(y)[2:]}", "month": f"{y}-{m + 1:02d}",
                 **{k: 0.0 for k in SERIES}, "income": 0.0}
        for r in rows.values():
            for sv, v in r.by_service.items():
                k = _bucket(sv)
                if k in point:
                    point[k] += v
            point["fixed"] += r.fixed
            point["income"] += r.income
        out.append(point)
    return out


def balance() -> dict:
    """Bilance: tento měsíc (zatím / odhad za celý měsíc) a od začátku provozu."""
    rows = report()
    spent = sum(r.total for r in rows.values())
    income = sum(r.income for r in rows.values())
    with session() as s:
        all_costs = s.exec(select(Cost)).all()
    variable_all = sum(c.amount_usd for c in all_costs if c.service != "income")
    income_all = sum(c.amount_usd for c in all_costs if c.service == "income")
    first = _start() or min((c.created_at.replace(tzinfo=UTC) if c.created_at.tzinfo is None else c.created_at
                             for c in all_costs), default=utcnow())
    monthly_fixed = sum(config().fixed_usd(f) for f in config().fixed)
    fixed_all = monthly_fixed * max(0.0, (utcnow() - first).total_seconds()) / (30.44 * 86400)
    proj = projection_usd()
    return {"spent": spent, "income": income, "result": income - spent,
            "projection": proj, "projected_result": income - proj, "monthly_fixed": monthly_fixed,
            "since": first, "all_costs": variable_all + fixed_all, "all_income": income_all,
            "all_result": income_all - variable_all - fixed_all}


def month_to_date_usd() -> float:
    return sum(r.total for r in report().values())


def projection_usd() -> float:
    """Odhad útraty za celý měsíc podle dosavadního tempa."""
    _, _, elapsed = _month_bounds(None)
    rows = report()
    variable = sum(r.variable for r in rows.values())
    fixed = sum(config().fixed_usd(f) for f in config().fixed)
    return (variable / elapsed if elapsed > 0.02 else variable * 30) + fixed


def over_budget() -> bool:
    cfg = config()
    return bool(cfg.budget_monthly_czk) and month_to_date_usd() * cfg.usd_czk > cfg.budget_monthly_czk


def money(usd: float) -> str:
    cfg = config()
    if cfg.currency.upper() == "CZK":
        return f"{usd * cfg.usd_czk:,.0f} Kč".replace(",", " ")
    return f"{usd:,.2f} $"


def format_table(rows: dict[str, Row]) -> str:
    services = ["claude", "openai_tts", "elevenlabs", "groq"]
    used = [sv for sv in services if any(sv in r.by_service for r in rows.values())]
    head = ["Kanál", *[{"claude": "Claude", "openai_tts": "Hlas", "elevenlabs": "ElevenLabs",
                        "groq": "Groq"}[sv] for sv in used], "Fixní", "Celkem", "Videí", "Za video", "Příjmy",
            "Zisk"]
    lines = []
    total = Row("CELKEM")
    for r in sorted(rows.values(), key=lambda r: -r.total):
        per = money(r.total / r.videos) if r.videos else "–"
        lines.append([r.client, *[money(r.by_service.get(sv, 0)) for sv in used], money(r.fixed),
                      money(r.total), str(r.videos), per, money(r.income), money(r.income - r.total)])
        for sv, v in r.by_service.items():
            total.by_service[sv] = total.by_service.get(sv, 0) + v
        total.fixed += r.fixed
        total.income += r.income
        total.videos += r.videos
    lines.append([total.client, *[money(total.by_service.get(sv, 0)) for sv in used], money(total.fixed),
                  money(total.total), str(total.videos),
                  money(total.total / total.videos) if total.videos else "–", money(total.income),
                  money(total.income - total.total)])
    widths = [max(len(str(x)) for x in col) for col in zip(head, *lines)]
    fmt = "  ".join(f"{{:<{w}}}" if i == 0 else f"{{:>{w}}}" for i, w in enumerate(widths))
    out = [fmt.format(*head), "-" * (sum(widths) + 2 * len(widths))]
    out += [fmt.format(*ln) for ln in lines[:-1]] + ["-" * (sum(widths) + 2 * len(widths)), fmt.format(*lines[-1])]
    return "\n".join(out)


def weekly_summary() -> str:
    week = report(since=utcnow() - timedelta(days=7))
    week_var = sum(r.variable for r in week.values())
    mtd = month_to_date_usd()
    proj = projection_usd()
    per_ch = ", ".join(f"{r.client} {money(r.variable)}" for r in sorted(week.values(), key=lambda r: -r.variable)
                       if r.variable)
    cfg = config()
    budget = ""
    if cfg.budget_monthly_czk:
        pct = mtd * cfg.usd_czk / cfg.budget_monthly_czk * 100
        budget = f"\nRozpočet: {pct:.0f} % z {cfg.budget_monthly_czk:,.0f} Kč".replace(",", " ")
    return (f"💰 Náklady\nTento týden (AI): {money(week_var)}" + (f" ({per_ch})" if per_ch else "")
            + f"\nMěsíc zatím (vč. fixních): {money(mtd)}\nOdhad za celý měsíc: {money(proj)}{budget}")


TOPUP_SERVICES = [
    ("claude", "Anthropic (Claude)", "https://console.anthropic.com/settings/billing"),
    ("openai_tts", "OpenAI (hlas)", "https://platform.openai.com/settings/organization/billing"),
    ("groq", "Groq (přepis)", "https://console.groq.com/settings/billing"),
    ("elevenlabs", "ElevenLabs (hlas)", "https://elevenlabs.io/app/subscription"),
]


def topup_advice() -> list[dict]:
    """Doporučené dobití kreditu podle spotřeby za posledních 30 dní (při málo datech odhad z configu)."""
    import math

    cfg = config()
    since = utcnow() - timedelta(days=30)
    totals: dict[str, float] = {}
    first: datetime | None = None
    with session() as s:
        for c in s.exec(select(Cost).where(Cost.created_at >= since, Cost.service != "income")):
            totals[c.service] = totals.get(c.service, 0) + c.amount_usd
            ts = c.created_at if c.created_at.tzinfo else c.created_at.replace(tzinfo=UTC)
            first = ts if first is None or ts < first else first
    days = max(1.0, min(30.0, (utcnow() - first).total_seconds() / 86400)) if first else 0.0
    out = []
    for key, label, url in TOPUP_SERVICES:
        estimate = cfg.topup.estimates.get(key)
        if key not in totals and estimate is None:
            continue  # služba se nepoužívá
        measured = totals.get(key, 0) / days * 30 if days else 0.0
        if days >= 7:
            monthly, basis = measured, f"skutečná spotřeba za {days:.0f} dní"
        else:
            monthly, basis = (estimate or measured), "odhad (zatím méně než 7 dní dat)"
        need = monthly * cfg.topup.weeks / 4.345
        rec = max(cfg.topup.min_usd, math.ceil(need / 5) * 5) if monthly > 0 else 0
        out.append({"key": key, "label": label, "url": url, "monthly_usd": monthly, "recommended_usd": rec,
                    "basis": basis, "weeks": cfg.topup.weeks})
    return out


def ensure_table() -> None:
    from clipper.db import engine

    SQLModel.metadata.create_all(engine(), tables=[Cost.__table__])


def costs_path() -> Path:
    from clipper.config import get_settings

    return get_settings().clients_dir.parent / "costs.yaml"
