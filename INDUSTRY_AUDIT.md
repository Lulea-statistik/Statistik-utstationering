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
