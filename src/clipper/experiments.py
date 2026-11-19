"""Experimenty u shortů: varianty (háček, pozadí) → statistiky z YouTube Studia → vyhodnocení.

Každý short dostane náhodně jednu variantu každého zapnutého experimentu (payload["exp"]).
Statistiky se nahrávají ručně jako export ze Studia (CSV nebo ZIP), protože Upload-Post
analytiku YouTube neposkytuje. Vyhodnocení používá medián – jeden virální short by průměr zkreslil.
"""

from __future__ import annotations

import csv
import io
import json
import random
import re
import statistics
import zipfile
from dataclasses import dataclass, field
from typing import NamedTuple
from datetime import UTC, datetime, timedelta

from sqlmodel import Field, SQLModel

from clipper.db import Clip, ClipKind, Post, PostStatus, Video, select, session, utcnow

# Popis háčků pro Claude (první věta scénáře)
HOOKS = {
    "question": "a pointed, specific QUESTION the viewer cannot answer yet "
                "(e.g. 'Why does Costco lose money on every hot dog it sells?')",
    "number": "a surprising, concrete NUMBER or statistic that comes from the source material - never "
              "invent one (e.g. 'One company now writes 94% of its code with AI.')",
    "contrarian": "a bold CONTRARIAN claim that challenges what most people believe "
                  "(e.g. 'Saving money is quietly making you poorer.')",
    "story": "the middle of a specific MOMENT: a person, a place, an action "
             "(e.g. 'In 1997, Apple had 90 days of cash left.')",
}

# Popis konce shortu pro Claude (délka scénáře + poslední věta)
ENDINGS = {
    "cta": "the standard format: 100-130 words, ending with a satisfying conclusion or lesson "
           "(a spoken call-to-action is appended automatically)",
    "loop": "a SEAMLESS LOOP: only 55-80 words (~22-32 seconds). Write the last sentence first: it must "
            "flow straight back into sentence 1, so that the hook reads as its continuation when the video "
            "restarts (e.g. last: 'And that is exactly why...' -> first: 'Costco loses money on every hot "
            "dog.'). No wrap-up, no 'so remember', no sign-off and no call-to-action: stop mid-momentum, "
            "the hook is the payoff the viewer hears next",
}

EXPERIMENTS = {"hook": "Háček (první věta)", "background": "Pozadí", "ending": "Konec a délka"}
VARIANT_LABELS = {
    "question": "otázka", "number": "číslo", "contrarian": "provokace", "story": "příběh",
    "stock": "záběry k tématu", "gameplay": "gameplay", "mix": "mix",
    "cta": "výzva k odběru (~45 s)", "loop": "smyčka (~25 s)",
}
# Podle čeho se určuje vedoucí varianta (výchozí: „zhlédnuto vs. přejeto“). Konec shortu nemění,
# kolik lidí ho přeskočí, ale kolik ho dokoukají / pustí znovu → průměrné procento zhlédnutí.
METRICS = {"ending": "avg_pct"}
MIN_N = 30  # shortů s daty na variantu, než je výsledek spolehlivý
MIN_AGE = timedelta(days=2)  # čerstvé shorty ještě sbírají zhlédnutí → do vyhodnocení nepočítat


class ShortStat(SQLModel, table=True):
    """Poslední importovaná čísla videa z YouTube Studia."""

    youtube_id: str = Field(primary_key=True)
    clip_id: int | None = Field(default=None, index=True)
    views: int = 0
    stayed_pct: float | None = None  # „zhlédnuto vs. přejeto“ (stayed to watch)
    avg_pct: float | None = None  # průměrné procento zhlédnutí
    imported_at: datetime = Field(default_factory=utcnow)


def label(variant: str) -> str:
    return VARIANT_LABELS.get(variant, variant)


def rotation(variants: list[str], n: int, rng: random.Random | None = None) -> list[str]:
    """n variant v náhodném pořadí, ale vyváženě (každá zhruba stejněkrát)."""
    if not variants:
        return []
    rng = rng or random.Random()
    out: list[str] = []
    while len(out) < n:
        block = list(variants)
        rng.shuffle(block)
        out.extend(block)
    return out[:n]


def hook_instructions(assigned: list[str]) -> str:
    """Pokyn pro Claude: který háček má mít který scénář (podle pořadí)."""
    rows = "\n".join(f"{i}. {h}: open with {HOOKS[h]}" for i, h in enumerate(assigned, 1))
    return ("\n\nHook experiment (required): sentence 1 of each script must use the hook style assigned "
            f"to its position in your list. Keep the hook honest and specific.\n{rows}")


def ending_instructions(assigned: list[str]) -> str:
    """Pokyn pro Claude: jaký konec a délku má mít který scénář (podle pořadí)."""
    rows = "\n".join(f"{i}. {e}: write {ENDINGS[e]}" for i, e in enumerate(assigned, 1))
    return ("\n\nEnding experiment (required, overrides the word count above): each script must use the "
            f"format assigned to its position in your list.\n{rows}")


# ---------------------------------------------------------------- import ze Studia

YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _num(raw: str | None) -> float | None:
    s = (raw or "").strip().replace("\xa0", "").replace(" ", "").rstrip("%")
    if not s or s in ("-", "—"):
        return None
    if "," in s and "." in s:  # 1,234.5
        s = s.replace(",", "")
    elif "," in s:  # 12,5 (česky) nebo 1,234 (tisíce)
        s = s.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+", s) else s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _csv_text(data: bytes, filename: str) -> str:
    if filename.lower().endswith(".zip") or data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".csv")]
            pick = next((n for n in names if "table" in n.lower() or "tabul" in n.lower()), None)
            if not pick and names:
                pick = names[0]
            if not pick:
                raise ValueError("ZIP neobsahuje CSV")
            data = z.read(pick)
    return data.decode("utf-8-sig")


def _find(headers: list[str], *keys: str, exact: bool = False) -> str | None:
    for h in headers:
        low = h.strip().lower()
        if any((low == k) if exact else (k in low) for k in keys):
            return h
    return None


def parse_export(data: bytes, filename: str = "") -> list[dict]:
    """Export z YouTube Studia (Analytika → Rozšířený režim → Exportovat) → řádky po videích."""
    rows = list(csv.DictReader(io.StringIO(_csv_text(data, filename))))
    if not rows:
        return []
    headers = list(rows[0].keys())
    # sloupec s ID videa = ten, kde nejvíc hodnot vypadá jako 11znakové YouTube ID
    id_col = max(headers, key=lambda h: sum(bool(YT_ID.match((r.get(h) or "").strip())) for r in rows))
    if not any(YT_ID.match((r.get(id_col) or "").strip()) for r in rows):
        raise ValueError("V CSV chybí sloupec s ID videa (Content / Obsah)")
    views = _find(headers, "views", "zhlédnutí", "počet zhlédnutí", exact=True)
    avg = _find(headers, "average percentage viewed", "průměrné procento", "průměrná míra sledování")
    stayed = _find(headers, "stayed to watch", "swiped", "zůstal", "přejet")
    title = _find(headers, "video title", "název videa")
    out = []
    for r in rows:
        vid = (r.get(id_col) or "").strip()
        if not YT_ID.match(vid):
            continue  # řádek „Total“ apod.
        out.append({"youtube_id": vid, "views": int(_num(r.get(views)) or 0) if views else 0,
                    "avg_pct": _num(r.get(avg)) if avg else None,
                    "stayed_pct": _num(r.get(stayed)) if stayed else None,
                    "title": (r.get(title) or "").strip() if title else ""})
    return out


YT_IN_RESPONSE = re.compile(r'"platform":\s*"youtube"[^{}]*?"platform_post_id":\s*"([A-Za-z0-9_-]{11})"'
                            r'|"platform_post_id":\s*"([A-Za-z0-9_-]{11})"[^{}]*?"platform":\s*"youtube"')


def _response_youtube_ids(raw: str) -> list[str]:
    """YouTube ID z uložené odpovědi Upload-Post. Odpověď se ukládá oříznutá na 4000 znaků, takže
    nemusí jít o platný JSON – pak se ID hledá přímo v textu."""
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return [a or b for a, b in YT_IN_RESPONSE.findall(raw)]
    return [r["platform_post_id"] for r in (data.get("results") or [])
            if r.get("platform") == "youtube" and r.get("platform_post_id")]


def youtube_ids() -> dict[str, int]:
    """YouTube ID → clip_id u publikovaných příspěvků."""
    out: dict[str, int] = {}
    with session() as s:
        posts = list(s.exec(select(Post).where(Post.status == PostStatus.PUBLISHED)))
    for p in posts:
        for vid in _response_youtube_ids(p.response):
            out[vid] = p.clip_id
    return out


def _norm_title(t: str) -> str:
    t = re.sub(r"#shorts\b", "", t or "", flags=re.I).replace("…", "")
    return re.sub(r"\s+", " ", t).strip().lower()


def _title_ids() -> dict[str, int]:
    """Název → clip_id u publikovaných shortů (záloha, když ID v odpovědi chybí). Jen jednoznačné názvy."""
    with session() as s:
        clips = list(s.exec(select(Clip).join(Post, Post.clip_id == Clip.id)
                            .where(Clip.kind == ClipKind.SHORT, Post.status == PostStatus.PUBLISHED)))
    seen: dict[str, set[int]] = {}
    for c in clips:
        seen.setdefault(_norm_title(c.title), set()).add(c.id)
    return {t: next(iter(ids)) for t, ids in seen.items() if t and len(ids) == 1}


class ImportResult(NamedTuple):
    matched: int  # našich publikovaných videí
    total: int  # řádků v exportu
    no_variant: int  # našich bez varianty (vznikly před zapnutím experimentu) → ve vyhodnocení nebudou
    fresh: int  # s variantou, ale mladších než MIN_AGE → zatím „čeká“


def import_stats(rows: list[dict]) -> ImportResult:
    """Uloží čísla. Páruje podle YouTube ID z odpovědi Upload-Post, jinak podle názvu videa."""
    ids, titles = youtube_ids(), _title_ids()
    now = utcnow()
    matched: set[int] = set()
    with session() as s:
        for r in rows:
            r = dict(r)
            title = r.pop("title", "")
            clip_id = ids.get(r["youtube_id"]) or titles.get(_norm_title(title))
            if clip_id is not None:
                matched.add(clip_id)
            s.merge(ShortStat(clip_id=clip_id, imported_at=now, **r))
        s.commit()
        no_variant = fresh = 0
        for c, p in s.exec(select(Clip, Post).join(Post, Post.clip_id == Clip.id)
                           .where(Clip.id.in_(list(matched)), Post.status == PostStatus.PUBLISHED)):
            if not set(c.payload.get("exp") or {}) & set(EXPERIMENTS):
                no_variant += 1
            elif _utc(now) - _utc(p.scheduled_at) < MIN_AGE:
                fresh += 1
    return ImportResult(len(matched), len(rows), no_variant, fresh)


# ---------------------------------------------------------------- vyhodnocení

def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def _median(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


@dataclass
class VariantRow:
    variant: str
    label: str
    published: int = 0  # publikovaných shortů s touto variantou
    with_data: int = 0  # z nich s importovanými čísly (a aspoň 2 dny starých)
    waiting: int = 0  # vyšlo, ale čísla zatím nejsou (mladší 2 dnů nebo ještě nebyly v exportu)
    views: float | None = None  # medián zhlédnutí
    stayed: float | None = None  # medián „zhlédnuto“ v %
    avg_pct: float | None = None  # medián průměrného procenta zhlédnutí
    leader: bool = False


@dataclass
class ExperimentReport:
    client: str
    key: str
    title: str
    rows: list[VariantRow] = field(default_factory=list)
    active: bool = True  # experiment je v configu zapnutý
    enough: bool = False  # každá varianta má aspoň MIN_N shortů s daty
    metric: str = "stayed"  # podle čeho se určuje vedoucí varianta (stayed | avg_pct | views)


def report() -> list[ExperimentReport]:
    from clipper.config import load_clients

    clients = load_clients()
    with session() as s:
        items = list(s.exec(select(Clip, Video, Post).join(Video, Clip.video_id == Video.id)
                            .join(Post, Post.clip_id == Clip.id)
                            .where(Clip.kind == ClipKind.SHORT, Post.status == PostStatus.PUBLISHED)))
        stats = {st.clip_id: st for st in s.exec(select(ShortStat).where(ShortStat.clip_id.is_not(None)))}
    groups: dict[tuple[str, str], dict[str, list]] = {}
    for name, cfg in clients.items():  # zapnuté experimenty se ukážou i bez dat
        exp = cfg.explainer.experiments
        for key in EXPERIMENTS:
            for v in getattr(exp, key):
                groups.setdefault((name, key), {}).setdefault(v, [])
    for c, v, p in items:
        for key, variant in (c.payload.get("exp") or {}).items():
            if key in EXPERIMENTS and variant in VARIANT_LABELS:  # neznámé = vymyšlené Claudem (např. „lesson“)
                groups.setdefault((v.client, key), {}).setdefault(variant, []).append((c, p))
    out = []
    for (client, key), variants in groups.items():
        cfg = clients.get(client)
        rep = ExperimentReport(client, key, EXPERIMENTS[key],
                               active=bool(cfg and getattr(cfg.explainer.experiments, key)))
        for variant, pairs in variants.items():
            row = VariantRow(variant, label(variant), published=len(pairs))
            data = [stats[c.id] for c, p in pairs if c.id in stats
                    and _utc(stats[c.id].imported_at) - _utc(p.scheduled_at) >= MIN_AGE]
            row.with_data = len(data)
            row.waiting = row.published - row.with_data
            row.views = _median([d.views for d in data])
            row.stayed = _median([d.stayed_pct for d in data if d.stayed_pct is not None])
            row.avg_pct = _median([d.avg_pct for d in data if d.avg_pct is not None])
            rep.rows.append(row)
        rep.rows.sort(key=lambda r: list(variants).index(r.variant))
        wanted = METRICS.get(key, "stayed")
        rep.metric = wanted if any(getattr(r, wanted) is not None for r in rep.rows) else "views"
        scored = [r for r in rep.rows if getattr(r, rep.metric) is not None]
        if len(scored) >= 2:
            max(scored, key=lambda r: getattr(r, rep.metric)).leader = True
        rep.enough = bool(rep.rows) and all(r.with_data >= MIN_N for r in rep.rows)
        out.append(rep)
    order = list(clients)
    out.sort(key=lambda r: (order.index(r.client) if r.client in order else 99, list(EXPERIMENTS).index(r.key)))
    return out


def last_import() -> datetime | None:
    with session() as s:
        st = s.exec(select(ShortStat).order_by(ShortStat.imported_at.desc())).first()
    return st.imported_at if st else None
