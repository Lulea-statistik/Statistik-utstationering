# Branschuppgifter – verifieringspilot

Detta är ett separat, skrivskyddat verifieringssteg före automatiserad daglig branschhämtning.

- Källan är Arbetsmiljöverkets publika sökformulär. Branschkoder och namn läses från formuläret vid körning; ingen gissning baserad på arbetsgivarnamn.
- Sök först alla branscher per kommun. Dela sedan branschlistan i två grupper, fortsätt rekursivt i grupper med resultat. Varje delning måste ge exakt samma registreringar som föräldern utan överlapp. Uppdelningen sparar anrop jämfört med en full genomgång av tomma branscher.
- Matcha inom samma kommun med detalj-ID, arbetsgivare, adress och antal arbetstagare. Jämför registreringar som multiset, så även dubbletter upptäcks. Sök totalsumman igen efter uppdelningen; ändringar under körningen underkänner kontrollen.
- Kod 00 är källans uttryckliga "Bransch saknas", inte ett antagande eller ett nollvärde. Oidentifierade poster får aldrig godtyckligt kod 00.
- Detalj-ID används bara i minnet. Rapporten innehåller endast aggregerade värden, branschvärden, sökstatus och avstämningar. Ingen rå HTML, identifierare, namn eller adress skrivs ut i rapporten.
- Begränsad anropsbudget, paus mellan anrop, ingen parallell sökning. Källa med okänd struktur, pagineringsfel, överlapp, förändrad baslinje eller ej verifierad filteråtergivning innebär inte godkänd kontroll. Första källkörningen visade att tomma branschgrupper kan sakna nolltext. Ett sådant tomt resultat får därför bara behandlas som en preliminär nollkandidat om samma kommun- och branschfilter återges exakt, sökformuläret finns kvar, det gäller första resultatsidan och inga möjliga datarader finns utan detaljlänkar. Syskongruppen måste därefter täcka hela föräldragrupperingen exakt, och slutbaslinjen måste stämma. Rapporten skiljer på uttryckliga nollträffar och avstämda tomma kandidater.
- En godkänd kontroll visar att det observerade urvalet kan delas upp med källans filter under den aktuella körningen. Den garanterar inte att äldre anmälningar kan klassificeras eller att arbetsgivare alltid anmält rätt bransch.
- Måttet är summerat antal registrerade arbetstagare, inte nödvändigtvis unika personer.

## Körning

GitHub Actions: **Verifiera branschfilter för utstationering**. Workflowen startas på relevanta PR-ändringar och kan startas manuellt efter merge. Resultat: artifact `branschverifiering` och sammanfattning i körningen. Ingen commit till `data/`, inga ändringar i ordinarie scraper och inga nya diagram i piloten.

Lokalt med installerade beroenden och Chromium:

```bash
python -m unittest -v test_industry_audit
python audit_industry_coverage.py --max-searches 220 --delay 1.5
```
