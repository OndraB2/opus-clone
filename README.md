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
| `clipper remix-audio [id…]` | znovu smíchá hudbu a hlas podle `music_gap_db` (bez ID = klipy ke schválení) |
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
- **Dlouhá videa z Wikipedie** (`explainer.wiki`): ve vybrané dny (výchozí středa a sobota) vznikne 8–10minutový dokument o firmě nebo zakladateli. Fakta jsou jen z článku, text vlastními slovy. Popisek uvádí zdroj a licenci CC BY-SA 4.0. Výběr tématu:
  1. Tvoje fronta `wiki.topics` má přednost a bere se v zadaném pořadí.
  2. Když je fronta prázdná, Claude navrhne 12 příběhů s dramatickým obloukem (pád, comeback, rivalita), přednostně známé firmy a lidi.
  3. Návrhy se seřadí podle zájmu (`rank_by_views: true`): průměrná denní čtenost článku na Wikipedii za posledních 60 dní (Wikimedia Pageviews, zdarma). Téma, kterému čtenost za poslední 2 týdny roste (je ve zprávách), dostane bonus až ×1,7. Mírný bonus má i pořadí od Claude. Články pod `min_daily_views` (výchozí 200 čtení za den) jdou až na konec.
  4. Použije se první, který existuje, není rozcestník, má aspoň `min_article_chars` znaků a ještě nebyl. Pořadí s čísly je v logu (`Téma … čtení/den`).
  ```bash
  uv run clipper wiki -c mychannel                     # další téma
  uv run clipper wiki -c mychannel --topic "Theranos"   # konkrétní článek
  ```
- **Úklid** maže i soubory videí publikovaných před víc než 30 dny (`PUBLISHED_KEEP_DAYS`). Na YouTube už jsou a záznam v databázi zůstává.

**Hudba na pozadí:**
- Skladby dej do složky kanálu (`music_dir`, např. `assets/music/stoic/`) **lokálně** a nasaď. Deploy synchronizuje s `--delete`, takže soubory nahrané jen na server by smazal. Formáty: mp3, m4a, wav, ogg, flac, aac.
- Každé video dostane jednu náhodnou skladbu, u dlouhých videí hraje ve smyčce. Použitá skladba se ukládá ke klipu.
- **Hlasitost** nastavuje `music_gap_db`: o kolik dB je hudba tišší než hlas (Distilled 18, Marble Mind 20; větší číslo = tišší hudba, běžně 16–24). Skladby jsou nahrané různě hlasitě, u současných se liší až o 17 dB. Proto se každá skladba i každý hlas změří (LUFS) a hudba se pokaždé posadí na stejný odstup. Naměřené hodnoty skladeb se ukládají do `data/music_loudness.json`.
- **Přemíchání zvuku hotových klipů** po změně `music_gap_db`:
  ```bash
  docker compose exec clipper clipper remix-audio            # všechny klipy ke schválení
  docker compose exec clipper clipper remix-audio 412 413    # konkrétní klipy
  ```
  Obraz i hlas zůstanou stejné a nic se neplatí, znovu se smíchá jen hlas s hudbou. Už vydané klipy se přeskočí. Náhled v Telegramu zůstane původní, nový zvuk uslyšíš v panelu. Dlouhá videa vyrobená před uložením skladby dostanou při přemíchání jinou skladbu.
- Duplicitní soubor stejné skladby se losuje dvakrát častěji.

**Vzhled videí** (`explainer` a `subtitles` v configu kanálu):
- **Titulky:** font kanálu (Distilled Montserrat Black, Marble Mind Cinzel Black). Statické řezy jsou v `assets/brand/fonts/subtitles/`, protože libass neumí vybrat řez z variabilního fontu. Barvou kanálu se zvýrazní jen klíčová slova, která u každé věty označí Claude (`emphasis`; u starších scénářů čísla). Právě vyslovené slovo krátce „poskočí“.
- **Úvodní nadpis** v pruhu barvy kanálu (`subtitles.title_box: true`).
- **Pohyb kamery** (`motion: true`): stock záběry se pomalu posouvají, gameplay se nehýbe.
- **Barevné ladění** (`grade`): `punchy` (kontrast a sytost, Distilled), `warm` (teplé, mírně odbarvené, Marble Mind), `none`.
- **Ukazatel průběhu** (`progress_bar: true`): tenký pruh v barvě kanálu nahoře, jen u shortů.
- **Animované infografiky** (shorty i dlouhá videa): Claude u věty se skutečným číslem ze zdroje vybere šablonu a dodá data (pole `graphic` ve scénáři), kód ji vykreslí přes ztmavený záběr v barvách a fontu kanálu (`thumbnail.font`):
  - `counter`: velké číslo, které naskakuje od nuly („$20B“);
  - `compare`: dva rostoucí sloupce („94 % vs. 30 %“);
  - `timeline`: 2–4 data postupně na ose (wiki dokumenty).

  Nejvýš 2 grafiky na short (nikdy na první větu s nadpisem) a jedna na kapitolu dlouhého videa. Velká čísla se zkrátí (383 285 000 000 → $383.3B). Neplatná data (chybějící hodnota, nesmyslný rok) se přeskočí a video vznikne i bez grafiky. Infografiky se objeví u scénářů napsaných po nasazení.
- **Dlouhá videa: karty kapitol a popisky jmen.** Na začátku každé kapitoly se ukáže karta („CHAPTER 2“ + název). Když se poprvé objeví klíčová osoba nebo firma, zobrazí se vlevo dole popisek se jménem a rolí nebo rokem (pole `lower_third` ve scénáři). Karty mají přednost před infografikami a ty před popisky. Vrstvy se nikdy nepřekrývají a popisek se v případě potřeby zkrátí.
- **Wiki dokumenty: skutečné fotky z Wikimedia Commons.** K článku se načtou obrázky s volnou licencí (CC BY, CC BY-SA, CC0, public domain). Obrázky „fair use“, jako loga a plakáty, na Commons nejsou, takže se vynechají samy. Claude dostane jejich seznam s popisy a ke větám, které fotka opravdu ukazuje, ji přiřadí (pole `photo`, každou nejvýš dvakrát). Fotka se pomalu posouvá. Když nesedí poměr stran (portrét ve videu na šířku), je celá na rozmazaném pozadí, takže se nic neořízne. Autor, licence a odkaz jdou do popisku videa („Photos (Wikimedia Commons)“). Když se popisek nevejde do limitu YouTube 5000 znaků, odkazy se vynechají. Fotky se cachují v `data/commons/`. U témat bez volných fotek zůstanou stock záběry.
- **Kontrola záběrů** (`verify_broll: true`): ke každé větě se vezmou 3–4 kandidáti ze stocku a Claude podle náhledů seřadí ty, které k větě opravdu sedí. Nevhodné se vyřadí i z náhradního výběru. Model `verify_model` je výchozí `claude-haiku-5-5`, což vychází zhruba na 0,001 $ za short a 0,01 $ za dlouhé video. Na Opusu by to bylo zhruba 30–50× dražší. Když kontrola selže, záběry se vyberou postaru. Vypíná se `verify_broll: false`.
- **Zvukové efekty** (jen shorty), soubory do podsložek `assets/sfx/`:
  - `hit/`: úder na začátku spolu s nadpisem;
  - `whoosh/`: na střizích, nejvýš jednou za 2 s;
  - `pop/`: na klíčových slovech, nejvýš jednou za 1,5 s.

  Z každé složky se losuje. Hlasitost se měří jako u hudby; `sfx_gap_db` (výchozí 12) říká, o kolik dB jsou efekty tišší než hlas. Prázdná složka znamená žádné efekty. Zdroj zdarma bez nutnosti uvádět autora: Pixabay Sound Effects. Stejně jako hudbu je přidávej lokálně a nasaď.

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
    ending: [cta, loop]                    # konec a délka shortu
```

**Hook (háček)** se přiděluje už při psaní scénářů: Claude dostane pro každý scénář předepsaný typ první věty. **Ending (konec a délka)** se přiděluje taky při psaní scénářů:
- `cta` je dosavadní short (100–130 slov, ~45 s) s mluvenou výzvou k odběru na konci;
- `loop` je smyčka (55–80 slov, ~25 s). Poslední věta plynule navazuje na první, takže když se short přehraje znovu, divák si přechodu nevšimne. Mluvená výzva odpadá a jde jen do popisku. Hlas nemá ticho na konci a na začátku nezazní úder (`hit`), aby přechod nebyl slyšet.

Vedoucí varianta se u `ending` určuje podle *průměrného procenta zhlédnutí*, protože konec nemění, kolik lidí short přeskočí. U smyčky může být přes 100 %. Ostatní experimenty se řídí podílem „zhlédnuto vs. přejeto“. **Background (pozadí)** se přidělí při vzniku klipu a platí i při přerenderování. Experiment vypneš prázdným seznamem nebo smazáním řádku. Najednou testuj jen 1–2 věci.

**Vyhodnocení:**
1. Jednou za 2–4 týdny exportuj data z YouTube Studia: Analytika → Rozšířený režim → přidej metriky *Průměrné procento zhlédnutí* a *Zhlédnuto vs. přejeto* → Exportovat → CSV.
2. Nahraj ZIP nebo `Table data.csv` v panelu → **Experimenty** (nebo `clipper import-stats soubor.zip`).
3. Panel (nebo `clipper experiments`) ukáže pro každou variantu medián zhlédnutí, podíl „zhlédnuto vs. přejeto“ a průměrné procento zhlédnutí. Shorty mladší 2 dnů se nepočítají.

Výsledek je spolehlivý až od zhruba 30 shortů s daty na variantu, do té doby panel píše „zatím vede“. Vítěze pak nastav jako výchozí (např. `background: stock` a smaž ho z `experiments`) a otestuj další věc.

## Testy

```bash
uv run pytest -q
```
