# Slutlig branschkvalitetsgranskning

## Baslinje 2026-12-18

Granskningen kör samma klassificeringsmodul som webbplatsen, på grundhistoriken och branschhistoriken från main efter PR #7. 82 datum (2026-09-28–2026-12-18), 26 864 registreringsobservationer. Senaste grunddata ersätter eventuell äldre version av samma datum i historikfilen. Branschkällfilen innehåller 332 grupper, samtliga stäms av utan avvikelse.

### Historik före första branschobservationen (81 dagar)

Antalen nedan är **arbetstagarobservationer över datum**, inte unika arbetstagare. Samma person kan förekomma flera dagar eller på flera registreringar.

| Kommun | Registreringsobservationer | Arbetstagarobservationer | Skattad via registrering | Skattad via arbetsgivarnamn | Ej klassificerad | Täckning enbart registrering | Täckning inkl. namn |
|---|---:|---:|---:|---:|---:|---:|---:|
| Luleå | 6 147 | 38 684 | 32 784 | 3 607 | 2 293 | 84,75 % | 94,07 % |
| Boden | 20 385 | 302 790 | 247 257 | 6 385 | 49 148 | 81,66 % | 83,77 % |

En normaliserad arbetsgivarnyckel har motstridiga kända branschkoder och används inte för namnbaserade skattningar. Ingen exakt registreringsidentitet är motstridig. Kod 00 är inte historisk evidens för en känd bransch.

### Observerad dag 2026-12-18

| Kommun | Registreringar | Arbetstagare | Känd bransch | Kod 00 | Ej klassificerad |
|---|---:|---:|---:|---:|---:|
| Luleå | 77 | 491 | 478 | 13 | 0 |
| Boden | 255 | 3 758 | 3 274 | 484 | 0 |

Historisk matchningsgrad är täckning, inte ett mått på klassificeringens träffsäkerhet. Branschbyte, verksamhetsvariation och identiska företagsnamn kan ge fel även när matchningen är entydig. Historiska kod 00-värden extrapoleras inte. Observerade värden och skattningar särredovisas; skattningarna förändras när ny evidens blir tillgänglig.

## Fortlöpande kontroll

Kör `node audit_industry_dashboard.cjs` från repots rot med Node 22+ och Python 3. Skriptet stämmer av grupper, arbetstagarsummor, status och tidsordning, både med och utan skattningar, separat för varje datum och kommun. Det skriver en aggregerad JSON-rapport och en CSV med en rad per datum/kommun i `audit-output/` utan arbetsgivarnamn. Avvikelser i källkoppling eller summor ger felstatus. Källa och historiska filer ändras inte.

GitHub Actions kör numerisk granskning dagligen samt vid berörda pull requests och manuellt. Vid PR och manuell körning ingår ett separat Chromium-test med verkliga bibliotek och syntetiska data (ingen extern källhämtning) för filter, andelar, kartpopup, luckor, fokusdialoger och mobilbredd. Rapporter finns som Actions-artefakter.
