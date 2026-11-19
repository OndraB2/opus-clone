# The Asterisk – podklady pro založení kanálu

## Základní údaje (YouTube Studio → Přizpůsobení)

**Název kanálu:** The Asterisk

**Handle:** @TheAsteriskMoney

**Popis kanálu (About):**

> Every money story has an asterisk. The catch is always in the small print – we find it.
>
> Why does Costco lose money on hot dogs? Why do mortgages take 45 days? Why are the richest companies
> scared of tiny rivals? Every day, one short explains the detail most people miss behind a famous
> company, a price you pay or a career move – in under a minute. Every week, a longer documentary
> on the rise and fall of a company everyone knows.
>
> Ideas come from the best business, investing and tech podcasts, rewritten and explained in our own
> words. Narration uses an AI voice. Nothing here is financial advice.
>
> New short every day. Documentary every Saturday.

**Výzva k odběru (pod každým shortem, nastaveno v configu jako `cta`):** "Follow The Asterisk for the catch behind every money story."

**Klíčová slova kanálu:** money explained, business explained, how companies make money, personal finance, economics,
tech business, company stories, business documentary, why prices rise, careers

**Odkazy:** zatím žádné (případně později Instagram)

## Obrázky (assets/brand/asterisk/)

| Soubor | Kam |
|---|---|
| `logo_800.png` | Profilový obrázek (YouTube ho ořízne do kruhu) |
| `banner_2560x1440.png` | Obrázek banneru |
| `watermark_150.png` | Vodoznak videa (Přizpůsobení → Branding) |
| `wordmark_dark.png` | Logo s názvem (např. Instagram highlight, web) |

`banner_preview_zones.png` je jen kontrolní náhled se zónami (červená = vidět všude, modrá = počítač). Nenahrávat.

## Výchozí nastavení nahrávání (Nastavení → Výchozí nastavení nahrávání)

- Kategorie: Education
- Pozměněný obsah (AI use): No – neutrální AI vypravěč nad stock záběry nespadá do žádné ze čtyř kategorií
- Pro děti: Ne
- Komentáře: zapnuté

## Postup založení

1. Nový Google účet (ne ten, pod kterým jsou Distilled Ideas a Marble Mind).
2. Na tomto účtu založit kanál The Asterisk, ověřit telefonem (youtube.com/verify) kvůli vlastním miniaturám.
3. Nahrát logo, banner, popis a vodoznak z tohoto souboru.
4. V Upload-Post vytvořit profil `TheAsterisk` a připojit nový kanál.
5. V `config/clients/asterisk.yaml` nastavit `publish.enabled: true` a nasadit.
6. První 2–3 shorty pečlivě projít v Telegramu. Ručně je nenahrávat, test ukázal, že na způsobu nahrání nezáleží.
