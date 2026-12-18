# Branschuppgifter – verifieringspilot

Detta är ett separat, skrivskyddat verifieringssteg före automatiserad daglig branschhämtning.

- Källan är Arbetsmiljöverkets publika sökformulär. Branschkoder och namn läses från formuläret vid körning; ingen gissning baserad på arbetsgivarnamn.
- Sök först alla branscher per kommun. Dela sedan branschlistan i två grupper, fortsätt rekursivt i grupper med resultat. Varje delning måste ge exakt samma registreringsidentiteter som föräldern utan överlapp. Uppdelningen sparar anrop jämfört med en full genomgång av tomma branscher.
- Matcha inom samma kommun med detalj-ID, arbetsgivare och adress. Antalet arbetstagare är ett mätvärde, inte en del av identiteten. Flera resultatrader kan ha samma kombination av detalj-ID, arbetsgivare och adress. Bevara och jämför därför radmultipliciteten per gruppidentitet; den måste stämma exakt, och en gruppidentitet får inte förekomma i flera branscher. Redovisa upprepade identiteter och exakta dubblettrader separat (ingen automatisk deduplicering i pilotens råa källavstämning). Vid identiteter över sidgränser görs upp till fem ytterligare sökningar med varierande sidstorlek. I första hand väljs resultat utan sidgränsupprepning, som sedan måste avstämmas mot branschuppdelningen. Om en oberoende referens finns (t.ex. branschernas redan avstämda union) krävs exakt identitetsmultiset mot den, inte majoritetsbeslut mellan flera potentiellt felaktiga pagineringar. En upprepad mängd med sidgränsdubbletter är bara en preliminär kandidat. Riktade omkontroller av syskongrupper kan användas om den andra gruppen innehåller hela identitetsgrupper i föräldern. Sök totalsumman igen efter uppdelningen; om identiteter ändras prövas ett nytt kommunvis försök högst en gång. Om endast antal ändras redovisas variationen, och alla branschtal räknas med en gemensam referens per identitet. Slutsökningen väljs bara om dess identitetsmultiset exakt matchar den avstämda branschunionen. Om ingen riktad slutsökning matchar, men branschuppdelningen redan exakt matchar startbaslinjen, får pilotrapporten behålla det avstämda startvärdet med status `godkand_med_startreferens` och markera att slutsökningen inte verifierats. Ingen nyare lägesbild påstås då. Branschsumman måste stämma exakt mot vald referens; observerade antal från separata sökningar redovisas separat. Detta ger en gemensam referenstidpunkt men bevisar inte att varje branschvärde var konstant under insamlingen.
- Kod 00 är källans uttryckliga "Bransch saknas", inte ett antagande eller ett nollvärde. Oidentifierade poster får aldrig godtyckligt kod 00.
- Detalj-ID används bara i minnet. Rapporten innehåller endast aggregerade värden, branschvärden, sökstatus och avstämningar. Ingen rå HTML, identifierare, namn eller adress skrivs ut i rapporten.
- Begränsad anropsbudget, paus mellan anrop, ingen parallell sökning. Källa med okänd struktur, pagineringsfel, överlapp, förändrad identitetsmängd som kvarstår efter omförsök eller ej verifierad filteråtergivning innebär inte godkänd kontroll. Första källkörningen visade att tomma branschgrupper kan sakna nolltext. Ett sådant tomt resultat får därför bara behandlas som en preliminär nollkandidat om samma kommun- och branschfilter återges exakt, sökformuläret finns kvar, det gäller första resultatsidan och inga möjliga datarader finns utan detaljlänkar. Syskongruppen måste därefter täcka hela föräldragrupperingen exakt, och branschunionens identiteter måste stämma mot startbaslinjen. Rapporten skiljer på uttryckliga nollträffar och avstämda tomma kandidater.
- En godkänd kontroll visar att det observerade urvalet kan delas upp med källans filter under den aktuella körningen. Den garanterar inte att äldre anmälningar kan klassificeras eller att arbetsgivare alltid anmält rätt bransch.
- Måttet är summerat antal registrerade arbetstagare, inte nödvändigtvis unika personer.

## Körning

GitHub Actions: **Verifiera branschfilter för utstationering**. Workflowen startas på relevanta PR-ändringar och kan startas manuellt efter merge. Resultat: artifact `branschverifiering` och sammanfattning i körningen. Ingen commit till `data/`, inga ändringar i ordinarie scraper och inga nya diagram i piloten.

Lokalt med installerade beroenden och Chromium:

```bash
python -m unittest -v test_industry_audit
python audit_industry_coverage.py --max-searches 300 --delay 1.5
```

## Daglig branschinsamling (etapp 2)

`collect_industry_daily.py` körs separat från den ordinarie insamlingen. Workflow **Daglig branschinsamling** startas efter lyckad **Daglig utstationering**, vid relevanta kodändringar på main och som reserv kl. 09.30 svensk tid. Manuell start är också möjlig. Samma dagsfil med oförändrad checksumma samlas inte in på nytt. En äldre ordinarie dagsfil får inte berikas med dagens branschobservationer.

- Branscher med träffar i senaste verifierade källkörning söks **på nytt** individuellt. Alla andra aktuella koder söks i en restgrupp, och delas upp om de innehåller träffar. Startvärdena i `industry_seed.json` kommer från den godkända verifieringen 18 december 2026 och styr endast sökordning. Inga branscher antas vara oförändrade.
- Alla registreringsidentiteter och radmultipliciteter måste stämma mot en verifierad gemensam referens. Om den prioriterade metoden inte går att stämma av prövas full uppdelning en gång inom samma anropsbudget. Tidigare pilots hantering av instabil paginering och start-/slutreferens kvarstår.
- Resultatet kopplas till exakt gruppidentitet (kommun, detalj-ID, arbetsgivare, adress) i dagens befintliga `data/latest.csv`. Antal registreringar och arbetstagare är från den ordinarie filen, inte den senare branschsökningen. Samma dags branschobservation innebär inte att branschen säkert var identisk vid tidigare tidpunkt; observationstid och referenstyp sparas.
- `verifierad`: en källangiven kod; `bransch_saknas_kallan`: källans kod **00**; `ej_matchad`: ingen verifierad match i dagens källa; `saknar_verifierbar_identitet`: ogiltigt/saknat detalj-ID. De sista två har tom branschkod. Alla ordinarie rader ingår i totalsumman. Om en kommun med registreringar har noll matchningar stoppas publicering.
- Ingen ny rå arbetsgivarinformation lagras. Kopplingsnyckel `RowKey` är SHA-256 av UTF-8-kodat kompakt JSON med fyra strängar: `[Kommun, detalj-id i gemener, arbetsgivare, adress]`. Arbetsgivare/adress trimmas och sammanhängande blanktecken ersätts med ett mellanslag, som i befintlig Python-funktion `clean`. Vid ogiltig identitet används `["invalid", Kommun, rensad DetailURL, rensad arbetsgivare, rensad adress]`. Radnycklar grupperas per dag; `Registreringar` och `Arbetstagare` innehåller summerade ordinarie rader per identitet. Nyckeln är en pseudonymiserad kopplingsnyckel, inte en garanti för anonymitet.
- Paket: `data/industry/latest.csv`, `history.csv`, `daily/industry_YYYY-MM-DD.csv`, `daily/quality_YYYY-MM-DD.json`, `latest_quality.json`. Kvalitetsfilerna redovisar matchningsgrad, källans kod 00, ej matchat, källreferenser samt SHA-256 för ordinarie snapshot och branschfil.
- `historical_match_audit.json` mäter hur många äldre rader/registrerade arbetstagare som **skulle kunna** matchas på samma identitet mot dagens källa. Det är en granskningsindikator, inte historiskt verifierade branschvärden. Ingen historisk branschkod fylls retroaktivt; historiken byggs från verifierade dagspaket framåt.
- Vid insamlingsfel lämnas tidigare branschpaket och ordinarie statistik orörda. Om ordinarie dagsfil byts under körningen blockeras publicering. Workflowen får endast committa `data/industry/`. Aggregerad källrapport sparas i Actions-artifact, utan arbetsgivarnamn/adresser.
- Efter merge verifieras produktionsflödet och aktuell täckning innan webbgränssnittet byggs i etapp 3.

```bash
python -m unittest -v test_industry_audit test_industry_daily
python collect_industry_daily.py --dry-run  # endast verifiering, inga datafiler skrivs
```
