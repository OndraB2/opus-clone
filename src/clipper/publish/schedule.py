"""Přidělování publikačních slotů podle rozvrhu klienta."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from clipper.config import PublishConfig


def _utc(t: datetime) -> datetime:
    return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)


def next_slots(cfg: PublishConfig, taken_utc: list[datetime], count: int,
               now_utc: datetime | None = None, lead: timedelta = timedelta(minutes=15)) -> list[datetime]:
    """Vrátí `count` volných časů (UTC) podle slotů a limitu příspěvků za den.

    taken_utc: časy již naplánovaných příspěvků klienta (UTC; naivní časy se berou jako UTC).
    """
    tz = ZoneInfo(cfg.timezone)
    now = _utc(now_utc or datetime.now(UTC))
    taken = {_utc(t) for t in taken_utc}
    per_day = Counter(t.astimezone(tz).date() for t in taken)
    slots = sorted(time.fromisoformat(s) for s in cfg.slots)
    if not slots:
        raise ValueError("Rozvrh publikace nemá žádné sloty")

    out: list[datetime] = []
    day = now.astimezone(tz).date()
    for _ in range(366):
        for sl in slots:
            if len(out) >= count:
                return out
            local = datetime.combine(day, sl, tzinfo=tz)
            utc = local.astimezone(UTC)
            if utc < now + lead or utc in taken or per_day[day] >= cfg.max_per_day:
                continue
            out.append(utc)
            taken.add(utc)
            per_day[day] += 1
        day += timedelta(days=1)
    return out
