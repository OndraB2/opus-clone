"""Příkazová řádka: clipper add | process | worker | status | approve | reject | retry | poll."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import typer
from dotenv import load_dotenv

load_dotenv()  # ANTHROPIC_API_KEY apod. z .env i pro SDK, které čte os.environ

from clipper import pipeline  # noqa: E402
from clipper.config import get_client, get_settings  # noqa: E402
from clipper.db import Clip, ClipStatus, Post, Video, VideoStatus, select, session  # noqa: E402
from clipper.download import video_dir  # noqa: E402
from clipper.ingest import add_video  # noqa: E402

app = typer.Typer(help="Automatické klipy z dlouhých videí", no_args_is_help=True)


@app.callback()
def _setup(verbose: bool = typer.Option(False, "-v", "--verbose"),
           dry_run: bool = typer.Option(False, "--dry-run", help="Nepublikovat, jen logovat")):
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpx2", "httpcore", "apscheduler", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if dry_run:
        os.environ["DRY_RUN"] = "true"
        get_settings.cache_clear()


@app.command()
def add(source: str = typer.Argument(..., help="YouTube URL nebo cesta k souboru"),
        client: str = typer.Option(..., "--client", "-c"),
        now: bool = typer.Option(True, help="Hned zpracovat (jinak jen do fronty)"),
        selector: str = typer.Option("auto", help="auto | llm | heuristic"),
        force: bool = typer.Option(False, help="Ignorovat min. délku zdroje")):
    """Přidá video do fronty a (výchozí) ho rovnou zpracuje až po hotové klipy."""
    get_client(client)  # ověří konfiguraci
    v, added = add_video(client, source)
    typer.echo(f"{'Přidáno' if added else 'Už existuje'}: {v.id} [{v.status}]")
    if now:
        pipeline.process_video(v.id, selector, force)
        _print_clips(v.id)


@app.command()
def explain(source: str = typer.Argument(..., help="URL nebo soubor epizody (anglický podcast)"),
            client: str = typer.Option(..., "--client", "-c"),
            force: bool = typer.Option(True, help="Ignorovat min. délku zdroje")):
    """Explainer: z nápadů epizody vyrobí vlastní shorty s AI hlasem (klient musí mít mode: explainer)."""
    if get_client(client).mode != "explainer":
        raise typer.BadParameter(f"Klient {client} nemá v konfiguraci mode: explainer")
    v, added = add_video(client, source)
    typer.echo(f"{'Přidáno' if added else 'Už existuje'}: {v.id} [{v.status}]")
    pipeline.process_video(v.id, force=force)
    _print_clips(v.id)


@app.command()
def discover(client: str = typer.Option(..., "--client", "-c"),
             dry: bool = typer.Option(False, "--dry", help="Jen ukázat výběr, nic nepřidávat")):
    """Najde nové epizody v žebříčcích podcastů a nejlepší přidá do fronty (podle denního limitu)."""
    from clipper.ingest.discover import discover as run

    picks = run(get_client(client), dry_run=dry)
    if not picks:
        typer.echo("Nic nového (nebo vyčerpaný denní limit).")
    for e, p in picks:
        mins = f"{e.duration // 60} min" if e.duration else "? min"
        typer.echo(f"[{p.score:>3}] {e.podcast} — {e.title} ({mins}, {e.published:%Y-%m-%d})\n      {p.reason}")


@app.command()
def cleanup(dry: bool = typer.Option(False, "--dry", help="Jen ukázat, co by se smazalo")):
    """Uklidí disk: staré stock záběry, zastaralé hledání, audio po přepisu, zamítnuté klipy."""
    from clipper.cleanup import cleanup as run

    st = run(dry_run=dry)
    typer.echo(f"{'Smazalo by se' if dry else 'Smazáno'}: {st['files']} souborů, {st['bytes'] / 1e9:.2f} GB")


@app.command()
def wiki(client: str = typer.Option(..., "--client", "-c"),
         topic: str = typer.Option(None, help="Název článku na Wikipedii (jinak další z fronty / návrh Claude)"),
         force: bool = typer.Option(False, help="I když už dnes jedno vzniklo")):
    """Vyrobí dlouhé video (8–10 min) z článku Wikipedie."""
    from clipper.explainer.wiki import build_wiki_longform

    cfg = get_client(client)
    clip = build_wiki_longform(cfg, topic=topic, force=force)
    if not clip:
        typer.echo("Nic nevzniklo (dnes už hotovo, nebo žádné vhodné téma).")
        return
    pipeline._route_for_approval(clip, cfg)
    pipeline._save(clip)
    typer.echo(f"#{clip.id} {clip.title} ({clip.duration / 60:.1f} min) [{clip.status}]\n{clip.file_path}")
    typer.echo(clip.description)


@app.command()
def thumbnail(clip_id: int, text: str = typer.Option(None, help="Vlastní text (jinak navrhne Claude)")):
    """Nová miniatura dlouhého videa. U už zveřejněného videa ji rovnou vymění na YouTube."""
    import json as _json

    from clipper import costs, notify
    from clipper.db import Clip, Post, PostStatus, Video, select, session
    from clipper.explainer.thumbnail import make_thumbnail
    from clipper.publish import upload_post

    with session() as s:
        c = s.get(Clip, clip_id)
        v = s.get(Video, c.video_id) if c else None
        post = s.exec(select(Post).where(Post.clip_id == clip_id, Post.status == PostStatus.PUBLISHED)).first()
    if not c or not v:
        raise typer.BadParameter(f"Klip #{clip_id} neexistuje")
    cfg = get_client(v.client)
    with costs.context(cfg.name, f"thumbnail:{clip_id}"):
        out = make_thumbnail(cfg, Path(c.file_path), c.title, c.payload.get("description") or c.description,
                             text=text)
    with session() as s:
        c = s.get(Clip, clip_id)
        c.payload_json = _json.dumps({**c.payload, "thumbnail": str(out)})
        s.add(c)
        s.commit()
    typer.echo(f"Miniatura: {out}")
    notify.send_photo(out, f"🖼️ Nová miniatura k #{clip_id}")
    if post:  # už venku → vyměnit na YouTube
        ids = [r.get("platform_post_id") for r in (_json.loads(post.response or "{}").get("results") or [])
               if r.get("platform") == "youtube" and r.get("platform_post_id")]
        if ids:
            upload_post.set_youtube_thumbnail(cfg.publish, ids[0], out)
            typer.echo(f"Vyměněno na YouTube: https://youtube.com/watch?v={ids[0]}")


@app.command("remix-audio")
def remix_audio_cmd(clip_ids: list[int] = typer.Argument(None, help="ID klipů; bez ID = všechny ke schválení")):
    """Znovu smíchá hlas a hudbu podle aktuálního music_gap_db (obraz i hlas zůstanou, nic se neplatí)."""
    from clipper.db import ClipKind
    from clipper.explainer.compose import pick_music, remix_audio

    with session() as s:
        q = select(Clip, Video).join(Video, Clip.video_id == Video.id)
        q = q.where(Clip.id.in_(clip_ids)) if clip_ids else q.where(Clip.status == ClipStatus.AWAITING_APPROVAL)
        items = list(s.exec(q))
    done = 0
    for c, v in items:
        file = Path(c.file_path)
        voice = file.with_suffix(".voice.mp3")
        if c.kind not in (ClipKind.SHORT, ClipKind.LONGFORM) or not file.exists() or not voice.exists():
            typer.echo(f"#{c.id}: přeskočeno (chybí video nebo uložený hlas)")
            continue
        if c.status == ClipStatus.PUBLISHED:
            typer.echo(f"#{c.id}: přeskočeno (už vyšlo)")
            continue
        ex = get_client(v.client).explainer
        stored = c.payload.get("music")
        # starší klipy skladbu neukládaly: short ji má danou ID klipu, dlouhé video dostane novou
        music = Path(stored) if stored and Path(stored).exists() else pick_music(ex.music_dir, c.id)
        sfx = [(t, Path(f)) for t, f in c.payload.get("sfx") or [] if Path(f).exists()]
        remix_audio(file, voice, music, ex.music_gap_db, sfx, ex.sfx_gap_db)
        done += 1
        typer.echo(f"#{c.id} {c.title[:50]}: hotovo")
    typer.echo(f"Přemícháno {done} z {len(items)} klipů")


@app.command("import-stats")
def import_stats(path: Path):
    """Nahraje export z YouTube Studia (CSV nebo ZIP) pro vyhodnocení experimentů."""
    from clipper import experiments

    res = experiments.import_stats(experiments.parse_export(path.read_bytes(), path.name))
    typer.echo(f"Načteno {res.total} videí, z toho {res.matched} našich publikovaných"
               + (f", {res.no_variant} bez varianty (před zapnutím experimentu)" if res.no_variant else "")
               + (f", {res.fresh} mladších 2 dnů (započítají se příště)" if res.fresh else ""))


@app.command("experiments")
def experiments_cmd():
    """Vyhodnocení experimentů u shortů (medián zhlédnutí a „zhlédnuto vs. přejeto“)."""
    from clipper import experiments

    reps = experiments.report()
    if not reps:
        typer.echo("Žádný experiment není zapnutý (explainer.experiments v configu kanálu)")
    for rep in reps:
        typer.echo(f"\n{rep.client} · {rep.title}" + ("" if rep.active else " (vypnuto)")
                   + ("" if rep.enough else f"  – zatím málo dat (cíl {experiments.MIN_N} na variantu)"))
        for r in rep.rows:
            fmt = lambda x, suf="": "–" if x is None else f"{x:.0f}{suf}"  # noqa: E731
            typer.echo(f"  {'★' if r.leader else ' '} {r.label:<16} vyšlo {r.published:>3}  s daty {r.with_data:>3}"
                       f"  zhlédnutí {fmt(r.views):>6}  zhlédnuto {fmt(r.stayed, ' %'):>5}"
                       f"  ⌀ procento {fmt(r.avg_pct, ' %'):>5}")


@app.command()
def web(host: str = typer.Option("127.0.0.1"), port: int = typer.Option(8080)):
    """Webový panel (přehled, schvalování, plán, zdroje, náklady). Přístup jen přes Tailscale."""
    import uvicorn

    from clipper.web.app import app as web_app

    uvicorn.run(web_app, host=host, port=port, log_level="warning")


@app.command()
def costs(month: str = typer.Option(None, help="Měsíc RRRR-MM (výchozí aktuální)")):
    """Přehled nákladů a příjmů po kanálech (proměnné z API + poměrná část fixních)."""
    from clipper import costs as c

    rows = c.report(month)
    typer.echo(f"Náklady {month or 'tento měsíc'} (kurz {c.config().usd_czk} Kč/$):\n")
    typer.echo(c.format_table(rows))
    if not month:
        typer.echo(f"\nOdhad za celý měsíc: {c.money(c.projection_usd())}")
        typer.echo("\nDoporučené dobití kreditu (na %g týdnů):" % c.config().topup.weeks)
        for t in c.topup_advice():
            typer.echo(f"  {t['label']:<22} spotřeba ~{t['monthly_usd']:.1f} $/měs.  → dobít {t['recommended_usd']:.0f} $"
                       f"  – {t['basis']}")
        b = c.config().budget_monthly_czk
        if b:
            spent = c.month_to_date_usd() * c.config().usd_czk
            typer.echo(f"Rozpočet: {spent:,.0f} / {b:,.0f} Kč ({spent / b * 100:.0f} %)".replace(",", " "))


@app.command()
def income(amount: float = typer.Argument(..., help="Částka příjmu"),
           client: str = typer.Option(..., "--client", "-c"),
           currency: str = typer.Option("CZK", help="CZK | USD"),
           note: str = typer.Option("", help="Např. 'YouTube říjen', 'affiliate Amazon'")):
    """Zapíše příjem kanálu (YouTube, affiliate, sponzor…) – v přehledu pak vidíš zisk."""
    from clipper import costs as c

    usd = amount / c.config().usd_czk if currency.upper() == "CZK" else amount
    c.record("income", usd, amount, currency.upper(), note=note, client=client, ref="")
    typer.echo(f"Zapsán příjem {amount:g} {currency.upper()} pro {client}.")


@app.command()
def longform(client: str = typer.Option(..., "--client", "-c"),
             force: bool = typer.Option(False, help="Sestavit znovu, i když tento týden už existuje")):
    """Sestaví týdenní dlouhé video z nejlepších nápadů kanálu."""
    from clipper.explainer.longform import build_longform

    cfg = get_client(client)
    clip = build_longform(cfg, force=force)
    if not clip:
        typer.echo("Nic k sestavení (málo nápadů, nebo tento týden už hotovo – viz --force).")
        return
    pipeline._route_for_approval(clip, cfg)
    pipeline._save(clip)
    typer.echo(f"#{clip.id} {clip.title} ({clip.duration / 60:.1f} min) [{clip.status}]\n{clip.file_path}")
    typer.echo(clip.description)


@app.command()
def process(selector: str = typer.Option("auto")):
    """Jednorázově zpracuje frontu, naplánuje a odešle splatné příspěvky."""
    pipeline.handle_telegram_decisions()  # ✅/❌ z Telegramu
    n = pipeline.process_queue(selector)
    typer.echo(f"Zpracováno videí: {n}")
    typer.echo(f"Naplánováno klipů: {pipeline.schedule_approved()}")
    typer.echo(f"Odesláno: {pipeline.publish_due()}")
    pipeline.check_uploads()


@app.command()
def poll():
    """Jednorázově zkontroluje RSS kanály a složky klientů."""
    typer.echo(f"Nových videí: {pipeline.poll_sources() + pipeline.poll_books()}")


@app.command()
def worker():
    """Dlouho běžící proces pro server: vše automaticky podle časovačů."""
    from apscheduler.schedulers.blocking import BlockingScheduler

    from clipper import notify

    def safe(fn):
        def run():
            try:
                fn()
            except Exception:  # noqa: BLE001
                logging.getLogger("worker").exception("Úloha %s selhala", fn.__name__)
        run.__name__ = run.__qualname__ = fn.__name__
        return run

    # Denní výroba v PEVNÝCH časech (pražský čas) – nezávisle na tom, kdy se worker restartoval.
    # Opakované běhy jsou jen pojistka: denní limity a „už hotovo“ kontroly zabrání duplicitám.
    tz = "Europe/Prague"
    sched = BlockingScheduler(timezone=tz,
                              job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300})
    # průběžné úlohy (reagují na stav, na čase nezáleží)
    sched.add_job(safe(pipeline.poll_sources), "interval", minutes=15, next_run_time=_now())
    sched.add_job(safe(pipeline.process_queue), "interval", minutes=2, next_run_time=_now())
    sched.add_job(safe(pipeline.handle_telegram_decisions), "interval", seconds=30)
    sched.add_job(safe(pipeline.schedule_approved), "interval", minutes=1)
    sched.add_job(safe(pipeline.publish_due), "interval", minutes=1)
    sched.add_job(safe(pipeline.check_uploads), "interval", minutes=2)
    sched.add_job(safe(pipeline.heartbeat), "interval", minutes=1, next_run_time=_now())
    # pevný denní rozvrh
    sched.add_job(safe(pipeline.poll_books), "cron", hour="6,12,18", minute=0)       # části knih
    sched.add_job(safe(pipeline.discover_sources), "cron", hour="6,12,18", minute=0)  # epizody podcastů
    sched.add_job(safe(pipeline.maybe_build_wiki), "cron", hour="7,13", minute=0)     # st + so
    sched.add_job(safe(pipeline.maybe_build_longforms), "cron", hour="7,13", minute=30)  # neděle
    sched.add_job(safe(_cleanup_job), "cron", hour=4, minute=0)
    sched.add_job(safe(pipeline.costs_job), "cron", minute=5)
    notify.send("🤖 clipper worker spuštěn")
    sched.start()


def _cleanup_job():
    from clipper.cleanup import cleanup as run
    run()


def _now():
    from datetime import datetime
    return datetime.now()


@app.command()
def status(limit: int = 20):
    """Přehled posledních videí, klipů a naplánovaných příspěvků."""
    with session() as s:
        videos = list(s.exec(select(Video).order_by(Video.created_at.desc()).limit(limit)))
        for v in videos:
            err = f"  ⚠ {v.error[:80]}" if v.error else ""
            typer.echo(f"{v.status:<12} {v.client:<12} {v.id:<22} {v.title[:50]}{err}")
            for c in s.exec(select(Clip).where(Clip.video_id == v.id).order_by(Clip.idx)):
                post = s.exec(select(Post).where(Post.clip_id == c.id)).first()
                when = f" → {post.scheduled_at:%Y-%m-%d %H:%M} UTC [{post.status}]" if post else ""
                typer.echo(f"    #{c.id:<4} {c.kind:<8} {c.status:<18} {c.start:7.1f}–{c.end:7.1f}s  "
                           f"{c.title[:50]}{when}")


@app.command()
def approve(clip_id: int):
    """Ručně schválí klip k publikaci."""
    c = pipeline.decide(clip_id, True)
    typer.echo(f"Klip #{c.id}: {c.status}")


@app.command()
def reject(clip_id: int):
    """Zahodí klip."""
    c = pipeline.decide(clip_id, False)
    typer.echo(f"Klip #{c.id}: {c.status}")


@app.command()
def retry(video_id: str, from_step: str = typer.Option(
        "auto", help="auto | transcribe | select | render – od kterého kroku znovu")):
    """Znovu zpracuje video (po chybě nebo pro nový výběr klipů)."""
    try:
        pipeline.reset_video(video_id, from_step)
    except KeyError:
        raise typer.BadParameter(f"Video {video_id} neexistuje") from None
    pipeline.process_video(video_id, force=True)
    _print_clips(video_id)


def _print_clips(video_id: str) -> None:
    with session() as s:
        v = s.get(Video, video_id)
        typer.echo(f"\n{v.title} [{v.status}] jazyk={v.language or '?'}")
        if v.error:
            typer.echo(f"  ⚠ {v.error}")
        for c in s.exec(select(Clip).where(Clip.video_id == video_id).order_by(Clip.idx)):
            typer.echo(f"  #{c.id} {c.kind} {c.start:.1f}–{c.end:.1f}s ({c.duration:.0f}s) skóre {c.score} [{c.status}]")
            typer.echo(f"     {c.title}")
            if c.file_path:
                typer.echo(f"     {c.file_path}")


if __name__ == "__main__":
    app()
