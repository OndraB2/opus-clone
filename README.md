# clipper – automatické klipy z dlouhých videí

Z dlouhého videa (YouTube nebo soubor) automaticky:
1. stáhne metadata a heatmapu „Most replayed“ (yt-dlp), audio přepíše na slova s časy (Groq Whisper / lokální faster-whisper),
2. Claude vybere nejlepší 25–60s momenty (hook na začátku, uzavřená myšlenka) a napíše titulky, popisky a hashtagy v jazyce videa,
3. střihy zarovná na hranice vět, stáhne jen vybrané úseky, ořízne na 9:16 podle obličeje (YuNet) nebo použije rozmazané pozadí,
4. vypálí animované titulky (zvýraznění aktuálního slova), normalizuje hlasitost, přidá logo,
5. volitelně pošle klip na Telegram ke schválení ✅/❌,
6. naplánuje do slotů klienta a publikuje přes Upload-Post na YouTube Shorts, TikTok a Instagram Reels.

```
RSS / složka / ruční URL → yt-dlp → přepis → Claude výběr → render 9:16 + titulky → (schválení) → sloty → Upload-Post
```

## Rychlý start (lokálně)

```bash
uv sync --extra local          # --extra local = faster-whisper pro přepis bez API
cp .env.example .env           # doplň klíče
cp config/clients/demo.yaml config/clients/acme.yaml   # uprav podle klienta

uv run clipper --dry-run add "https://www.youtube.com/watch?v=…" -c acme
uv run clipper status
```

Hotové klipy jsou v `data/videos/<id>/clips/klip_N.mp4`.

Bez `ANTHROPIC_API_KEY` se použije jednoduchý heuristický výběr (okna kolem vrcholů heatmapy), což se hodí na testování. Bez `GROQ_API_KEY` nastav `TRANSCRIBER=local`.

## Příkazy

| Příkaz | Co dělá |
|---|---|
| `clipper add <url\|soubor> -c <klient>` | přidá video a hned ho zpracuje až po klipy (`--no-now` jen do fronty, `--force` ignoruje min. délku) |
| `clipper process` | jednorázově: zpracuje frontu, naplánuje schválené klipy, odešle splatné příspěvky |
| `clipper poll` | zkontroluje RSS kanály a složky klientů |
| `clipper worker` | běh na serveru: všechno výše automaticky podle časovačů |
| `clipper status` | přehled videí, klipů a plánu publikace |
| `clipper approve <id>` / `reject <id>` | ruční schválení / zahození klipu |
| `clipper retry <video_id> --from-step select` | nový výběr klipů (nebo `transcribe` / `render`) |
| `--dry-run` (před příkazem) | nic se nepublikuje, upload se jen zaloguje |

## Nový klient

1. `config/clients/<klient>.yaml`: zdroje (`youtube_channels` = channel ID `UC…`, nebo `folder`), délky klipů, styl titulků, logo, rozvrh slotů.
2. V Upload-Post vytvoř profil (`publish.profile`) a pošli klientovi odkaz na připojení jeho YT/TikTok/IG účtů. Hesla klienta nikdy neuvidíš.
3. Prvních pár týdnů doporučuju `approval: telegram`. Až výběr sedí, přepni na `auto`.
4. `publish.enabled: true`.

Při prvním načtení RSS se stávající videa jen označí jako viděná, zpracovávají se až nová (`backfill: true` to změní).

## Nasazení na VPS

Stačí např. Hetzner CX32 (4 vCPU / 8 GB). Render 60s klipu na CPU trvá asi 30–90 s.

```bash
git clone … && cd opus-clone
cp .env.example .env && nano .env
docker compose up -d --build
docker compose logs -f
docker compose exec clipper clipper status
```

**YouTube a IP datacenter:** YouTube často blokuje stahování ze serverů („Sign in to confirm you're not a bot“). Řešení:
- cookies z vedlejšího Google účtu (`YTDLP_COOKIES=/app/cookies.txt`, odkomentuj volume v `docker-compose.yml`),
- rezidenční proxy (`YTDLP_PROXY=http://user:pass@host:port`),
- nejspolehlivější je, když klient dodává soubory do `inbox/<klient>` (např. sync z Google Drive / Dropboxu přes rclone).

## Poznámky

- **Model:** výchozí je `claude-opus-5-5` s effort `high`. Na levnější provoz nastav `CLAUDE_MODEL=claude-sonnet-5-5`. Požadavek má zapnutý server-side fallback (`fallbacks: "default"`): když bezpečnostní filtr požadavek odmítne, API ho samo zkusí na doporučeném modelu.
- **Přepis:** Groq je rychlý a levný. Lokální `large-v3-turbo` na CPU zvládne zhruba 2× rychlost přehrávání. Občas vrací text bez interpunkce, výběr klipů ani titulky to ale nerozbije.
- **Heatmapa** existuje jen u videí s dostatkem zhlédnutí. U čerstvých videí se vybírá jen z přepisu.
- **Opakování po chybě:** video se zkusí znovu po 10 a 20 minutách. Po 3. neúspěchu má stav `failed` a přijde zpráva na Telegram. Upload je idempotentní (`Idempotency-Key`), takže se nic nepublikuje dvakrát.

## Testy

```bash
uv run pytest -q
```
