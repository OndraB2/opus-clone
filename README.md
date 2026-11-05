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
| `clipper import-stats <zip\|csv>` / `clipper experiments` | statistiky ze Studia → vyhodnocení experimentů u shortů |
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

## Explainer režim: vlastní videa s AI hlasem (monetizovatelné)

Místo stříhání cizích videí se z epizody vezme jen **myšlenka**. Claude k ní napíše **původní anglický scénář**, AI hlas ho namluví a pod něj se dají stock záběry (Pexels nebo Pixabay) nebo gameplay. Jednou týdně se z nejlepších nápadů složí **dlouhé video 16:9** s kapitolami.

```
epizoda → přepis (Groq) → Claude: nápady + původní scénáře → kontrola originality
        → hlas (OpenAI / ElevenLabs / Piper) → časování vět → záběry (Pexels / Pixabay / gameplay)
        → 1080×1920 + karaoke titulky + titulek s hookem + hudba → schválení → publikace
týdně:  nejlepší nápady → long-form scénář → 1920×1080 + kapitoly → YouTube
```

```bash
uv sync --extra tts                                    # Piper = hlas zdarma (offline)
uv run clipper explain "<URL epizody>" -c mychannel    # shorty z jedné epizody
uv run clipper longform -c mychannel                   # týdenní dlouhé video (jinak automaticky ve workeru)
```

Konfigurace je v `config/clients/mychannel.yaml` (`mode: explainer`). Klíče: `OPENAI_API_KEY` (hlas), `PIXABAY_API_KEY` nebo `PEXELS_API_KEY` (záběry, zdarma; Pexels občas pozastavuje vydávání klíčů, použít jde i oba). Bez nich se použije Piper a gameplay z `assets/gameplay/`.

**Pevný denní rozvrh workeru (pražský čas, nezávisí na restartu):**

| Čas | Úloha |
|---|---|
| 6:00 (+ 12:00, 18:00 jako pojistka) | hledání epizod podcastů + další části knih (v rámci denních limitů) |
| 7:00 (+ 13:00) | dlouhé video z Wikipedie ve dny `explainer.wiki.weekdays` (st, so) |
| 7:30 (+ 13:30) | týdenní kompilace v den `explainer.longform.weekday` (ne) |
| 4:00 | úklid starých souborů |
| každou hodinu :05 | kontrola rozpočtu, v neděli od 20:00 týdenní souhrn nákladů |

Zpracování fronty, schvalování, plánování a publikace běží průběžně (po 30 s až 2 min). Opakované běhy jsou jen pojistka: denní limity zabrání duplicitám.

**Miniatury dlouhých videí:** ke každému long-formu vznikne `thumbnail.jpg` (1280×720). Claude navrhne 2–4 slova (≈ 0,005 $), pozadí je stock fotka k tématu (Pixabay/Pexels), písmo a logo podle `explainer.thumbnail` kanálu. Miniatura přijde do Telegramu spolu s videem a odešle se s ním na YouTube (kanál musí být ověřený telefonem: youtube.com/verify). Jiná miniatura: `clipper thumbnail <ID> [--text "VLASTNÍ TEXT"]`, u už zveřejněného videa ji rovnou vymění.

**Cover Reelů na Instagramu:** ke každému shortu kanálu s Instagramem vznikne `short_N.cover.jpg` – čistý první záběr (bez titulků) a název uprostřed, aby se vešel do mřížky profilu (ořez 3:4). Zdarma, bez Claude; odešle se jako `cover_image`.

**Automatické hledání zdrojů (`sources.discover`):** zdroje nemusíš vybírat ručně. Worker denně v 6:00 pražského času (pojistka ve 12:00 a 18:00, když ráno nic nenašel):
1. načte top podcasty v kategoriích (žebříčky Apple Podcasts, nebo trending z Podcast Index),
2. z jejich RSS vezme epizody z posledních dní (bez trailerů a krátkých dílů),
3. Claude podle názvu a popisu vybere ty s nejsilnějšími nápady pro tvou niku (~0,06 $ za běh),
4. přidá jich do fronty jen tolik, kolik dovolí `episodes_per_day`.

Audio se stahuje přímo z RSS podcastu, takže na serveru nevadí blokování YouTube.

```bash
uv run clipper discover -c mychannel --dry   # ukáže, co by vybral, nic nepřidá
uv run clipper discover -c mychannel         # přidá do fronty (v rámci denního limitu)
```

**Gameplay na pozadí (`assets/gameplay/`):**
- Každé video dostane **jeden souvislý úsek**, obraz nikdy neskáče.
- Systém si v DB pamatuje použité pasáže, takže se mezi videi neopakují. Když je soubor skoro celý použitý, paměť se vynuluje.
- `background: gameplay`: gameplay přes celé video.
- `background: mix`: střídá se se stock záběry a gameplay při každém návratu plynule navazuje.
- `layout: split`: nahoře záběry k tématu, dole souvislý gameplay, titulky na švu.

Používej jen vlastní nahrávky nebo licencovaný gameplay. Zvuk z gameplaye se zahazuje.

**Opakování a cache:**
- **Stock záběry:** výsledky hledání i stažené klipy se cachují v `data/broll/`. Systém si pamatuje, které klipy kdy použil. Klip použitý za posledních `stock_reuse_days` (30) dní dostane znovu, jen když není z čeho jiného vybírat.
- **Gameplay:** rezervuje se přesně tolik, kolik video spotřebuje. Úsek se uloží ke klipu, takže přerenderování použije stejný a nic nového nespotřebuje.
- **Úklid** (`clipper cleanup`, worker ho spouští denně) maže:
  - stock klipy nepoužité 30 dní,
  - hledání starší 7 dní (pak se načtou čerstvé výsledky),
  - audio po přepisu,
  - soubory zamítnutých klipů.

  Hotové klipy a přepisy zůstávají. Lhůty jdou změnit v `.env` (`BROLL_KEEP_DAYS`, `SEARCH_CACHE_DAYS`, `REJECTED_KEEP_DAYS`).

**Další zdroje obsahu:**
- **Knihy, které jsou volným dílem** (`sources.books`, příklad `config/clients/stoic.yaml`): každý den se z Project Gutenberg vezme další část knihy (~3 500 slov) a Claude z ní napíše shorty. U volných děl smí scénář citovat jednu krátkou větu autora (`max_copied_words: 30`). Přepis se nedělá, Groq netřeba.
- **Dlouhá videa z Wikipedie** (`explainer.wiki`): ve vybrané dny (výchozí středa a sobota) vznikne 8–10minutový dokument o firmě nebo zakladateli. Téma se bere z tvé fronty `wiki.topics`, jinak ho navrhne Claude. Fakta jsou jen z článku, text vlastními slovy. Popisek uvádí zdroj a licenci CC BY-SA 4.0.
  ```bash
  uv run clipper wiki -c mychannel                     # další téma
  uv run clipper wiki -c mychannel --topic "Theranos"   # konkrétní článek
  ```
- **Úklid** maže i soubory videí publikovaných před víc než 30 dny (`PUBLISHED_KEEP_DAYS`). Na YouTube už jsou a záznam v databázi zůstává.

**Pravidla, aby šel kanál monetizovat:**
- Scénář je vlastními slovy. Automatická kontrola zahodí scénář s 10 a více slovy doslova z přepisu.
- Nepoužívá se audio ani video z podcastu a nenapodobuje se hlas hosta. Popisek uvádí zdroj nápadu („Idea inspired by…“) a AI hlas.
- U AI obsahu se posílá označení `is_aigc` (TikTok) a `is_ai_generated` (Instagram).
- Gameplay jen vlastní nahrávky nebo licencované. Hudba royalty-free (např. YouTube Audio Library), pro každý kanál vlastní složka: `assets/music/distilled/` a `assets/music/stoic/`.
- YouTube trestá masově vyráběný, šablonovitý obsah („inauthentic content“). Proto se střídají hlasy, nápady se neopakují (deduplikace) a slabé scénáře se zahazují. Ze začátku doporučuju `approval: telegram`.

**Cena:** zhruba 0,07–0,08 $ za short (Claude ~0,30 $ na epizodu ÷ ~4 scénáře, OpenAI TTS ~0,01 $, Groq ~0,002 $). Long-form vyjde zhruba na 0,20 $.

## Webový panel (přes Tailscale)

`clipper web` je ovládací panel, který na serveru běží jako služba `web` vedle workeru. Obsahuje:
- **Přehled:** vysílací plán obou kanálů (co vyšlo, co je naplánované, volné sloty, čára „teď“), shorty ke schválení a upozornění.
- **Ke schválení:** video, popisek, tlačítka Schválit a Zahodit. Funguje stejně jako tlačítka v Telegramu.
- **Plán:** plán na 3 dny, publikovaná videa s odkazy, selhané uploady s možností „Zkusit znovu“.
- **Zdroje:** epizody, knihy a články se stavem, chybami a tlačítkem „Zpracovat znovu“.
- **Náklady:** totéž co `clipper costs`, rozpočet a zápis příjmů.

Panel nemá přihlašování. Port je navázaný jen na `127.0.0.1` serveru a zvenku ho zpřístupňuje **Tailscale**, soukromá síť dostupná jen tvým zařízením.

Jednorázové nastavení na serveru:
```bash
curl -fsSL https://tailscale.com/install.sh | sh
tailscale up                                   # otevře odkaz pro přihlášení k tvému Tailscale účtu
tailscale serve --bg http://127.0.0.1:8080     # HTTPS v rámci tvé sítě
tailscale serve status                         # ukáže adresu, např. https://vmi3725906.tail1234.ts.net
```
Na počítač a telefon nainstaluj aplikaci Tailscale (stejný účet) a otevři adresu, kterou vypsal `tailscale serve status`. Z veřejného internetu panel dostupný není.

Lokálně: `uv run clipper web` → http://127.0.0.1:8080

## Náklady a příjmy

Každé placené volání (Claude, hlas OpenAI/ElevenLabs, Groq) se zapisuje do databáze s kanálem a zdrojem. Fixní náklady a rozpočet jsou v `config/costs.yaml` (částky v Kč, přepočet kurzem `usd_czk`).

```bash
clipper costs                         # tento měsíc po kanálech: Claude, hlas, Groq, fixní, za video, zisk
clipper costs --month 2026-11
clipper income 350 -c mychannel --note "YouTube listopad"   # příjem (CZK, nebo --currency USD)
```

- **Každou neděli po 20:00** přijde na Telegram souhrn: týden, měsíc zatím a odhad za celý měsíc.
- **Po překročení `budget_monthly_czk`** přijde varování. S `pause_on_budget: true` se navíc zastaví výroba nových videí, publikace schválených běží dál.
- **Ceny jsou odhad z ceníků.** Jednou měsíčně je porovnej s fakturami (console.anthropic.com, platform.openai.com, console.groq.com).

## Experimenty u shortů

Každý short dostane náhodně (ale vyváženě) jednu variantu každého zapnutého experimentu. Varianta je vidět jako štítek u klipu ve schvalování a v plánu. Zapíná se v configu kanálu:

```yaml
explainer:
  experiments:
    hook: [question, number, contrarian]   # první věta; k dispozici i story
    background: [gameplay, stock]          # přepíše background u shortů (dlouhá videa beze změny)
```

**Hook (háček)** se přiděluje už při psaní scénářů: Claude dostane pro každý scénář předepsaný typ první věty. **Background (pozadí)** se přidělí při vzniku klipu a platí i při přerenderování. Experiment vypneš prázdným seznamem nebo smazáním řádku. Najednou testuj jen 1–2 věci.

**Vyhodnocení:**
1. Jednou za 2–4 týdny exportuj data z YouTube Studia: Analytika → Rozšířený režim → přidej metriky *Průměrné procento zhlédnutí* a *Zhlédnuto vs. přejeto* → Exportovat → CSV.
2. Nahraj ZIP nebo `Table data.csv` v panelu → **Experimenty** (nebo `clipper import-stats soubor.zip`).
3. Panel (nebo `clipper experiments`) ukáže pro každou variantu medián zhlédnutí a podíl „zhlédnuto vs. přejeto“. Shorty mladší 2 dnů se nepočítají.

Výsledek je spolehlivý až od zhruba 30 shortů s daty na variantu, do té doby panel píše „zatím vede“. Vítěze pak nastav jako výchozí (např. `background: stock` a smaž ho z `experiments`) a otestuj další věc.

## Testy

```bash
uv run pytest -q
```
