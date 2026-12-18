"""Read-only pilot for the public Arbetsmiljöverket industry filter.

No production data writes. Reports contain aggregate counts only.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright
from scrape_utstationering import BASE_URL, scrape_current_page, click_next, clean

MUNICIPALITIES = {"Luleå": "2580", "Boden": "2582"}
ZERO = re.compile(
    r"\b(?:inga (?:träffar|resultat|utstationeringar|registreringar|poster)|"
    r"0\s*(?:träffar|resultat|utstationeringar|registreringar|poster)|"
    r"ingen utstationering)\b", re.I
)


class AuditError(RuntimeError):
    pass


def workers(records):
    return sum(key[-1] * count for key, count in records.items())


def describe(records):
    return {"registreringar": sum(records.values()), "arbetstagare": workers(records)}


def classify_empty(page_no, text, filters_echoed, search_form_present, candidate_rows):
    """Distinguish a source-confirmed zero from a guarded provisional empty.

    A provisional empty is accepted only as a candidate result. Its sibling must
    cover the complete parent exactly; the end-of-run baseline must also match.
    """
    if page_no != 1 or candidate_rows:
        raise AuditError("Tom resultatsida efter paginering eller oväntade tabellrader.")
    if ZERO.search(text):
        return "uttrycklig_nolltraff"
    if filters_echoed and search_form_present:
        return "tom_kandidat_for_avstamning"
    raise AuditError("Tomt sökresultat utan nolltext eller verifierat formulärurval.")


def record_key(row):
    """Match the actual registration/row; never match only on employer name."""
    parsed = urlparse(row.DetailURL)
    ids = parse_qs(parsed.query).get("id", [])
    if parsed.hostname not in {"www.av.se", "av.se"} or len(ids) != 1:
        raise AuditError("Resultatrad saknar verifierbar detaljidentifierare.")
    if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", ids[0], re.I):
        raise AuditError("Detaljidentifieraren har oväntat format.")
    count = re.sub(r"\s+", "", row.Arbetstagare)
    if not count.isdecimal() or not row.Arbetsgivare or not row.Plats:
        raise AuditError("Resultatrad saknar obligatoriskt fält eller giltigt antal.")
    return (row.Kommun, ids[0].lower(), clean(row.Arbetsgivare),
            clean(row.Plats), int(count))


def partition(codes, parent, query, leaves, checks):
    """Recursively split only non-empty groups; require an exact disjoint union."""
    if not parent:
        for code in codes:
            leaves[code] = Counter()
        return
    if len(codes) == 1:
        leaves[codes[0]] = parent
        return
    mid = len(codes) // 2
    left_codes, right_codes = codes[:mid], codes[mid:]
    left, right = query(left_codes), query(right_codes)
    union = left + right
    overlap = left & right
    missing, extra = parent - union, union - parent
    check = {
        "vanster": list(left_codes), "hoger": list(right_codes),
        "foralder": describe(parent), "vanster_resultat": describe(left),
        "hoger_resultat": describe(right), "saknas": describe(missing),
        "extra": describe(extra), "overlapp": describe(overlap),
    }
    checks.append(check)
    if missing or extra or overlap:
        raise AuditError("Branschgrupperna bildar inte en exakt, disjunkt uppdelning.")
    partition(left_codes, left, query, leaves, checks)
    partition(right_codes, right, query, leaves, checks)


def read_options(page):
    page.goto(BASE_URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_load_state("networkidle")
    options = page.locator("select#E option").evaluate_all(
        "(options) => options.map(o => ({value:o.value.trim(), label:o.textContent.trim()}))"
    )
    result = {}
    seen_codes = set()
    for option in options:
        value, label = option["value"], clean(option["label"])
        if value in {"", "0"}:
            # The live form uses 0 as the neutral helper-select value.
            if re.match(r"^00\s*[-–]", label):
                raise AuditError("Bransch 00 sammanfaller med neutralt formulärvärde.")
            continue
        match = re.match(r"^(\d{2})\s*[-–]\s*(.+)$", label)
        if not match or value in result or match[1] in seen_codes or re.search(r"\s", value):
            raise AuditError("Oväntad eller dubbel branschkod i sökformuläret.")
        seen_codes.add(match[1])
        result[value] = {"kod": match[1], "namn": match[2]}
    if len(result) < 2:
        raise AuditError("För få branscher i formuläret.")
    if "00" not in seen_codes:
        raise AuditError("Bransch 00 (saknas) hittades inte i formuläret.")
    return result


class LiveSearch:
    def __init__(self, page, options, report, max_searches, delay):
        self.page = page
        self.options = options
        self.report = report
        self.max_searches = max_searches
        self.delay = delay
        self.searches = 0

    def search(self, municipality, codes):
        if self.searches >= self.max_searches:
            raise AuditError("Anropsbudgeten uppnåddes innan verifieringen var klar.")
        if not codes or any(code not in self.options for code in codes):
            raise AuditError("Ogiltigt branschurval.")
        self.searches += 1
        entry = {"kommun": municipality, "branscher": [self.options[c]["kod"] for c in codes],
                 "status": "inledd"}
        self.report["sokningar"].append(entry)
        page = self.page
        time.sleep(self.delay)
        page.goto(BASE_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_load_state("networkidle")
        municipality_code = MUNICIPALITIES[municipality]
        # Same POST form as production, but only the requested industry group.
        page.locator("#SelectedCounties").evaluate("(el,v)=>{el.value=v}", municipality_code)
        page.locator("#Expertises").evaluate("(el,v)=>{el.value=v}", " ".join(codes))
        page.locator("select#C").select_option(value="0")
        page.locator("select#E").select_option(value="0")
        page.locator("#ContractorName").fill("")
        page.locator("#SelectedHitsPerPage").select_option(value="50")
        with page.expect_navigation(wait_until="domcontentloaded", timeout=60000):
            page.locator("#posting-search-form").evaluate("(form)=>form.submit()")
        page.wait_for_load_state("networkidle")
        if urlparse(page.url).hostname not in {"www.av.se", "av.se"}:
            raise AuditError("Sökningen lämnade den förväntade domänen.")
        # Validate echoed filter when the source provides it; absent echo is flagged.
        echo = page.locator("#Expertises")
        county_echo = page.locator("#SelectedCounties")
        industry_value = echo.input_value().strip() if echo.count() == 1 else ""
        county_value = county_echo.input_value().strip() if county_echo.count() == 1 else ""
        if industry_value and set(re.split(r"[\s,;]+", industry_value)) != set(codes):
            raise AuditError("Branschfiltret återges inte korrekt av sökresultatet.")
        if county_value and county_value != municipality_code:
            raise AuditError("Kommunfiltret återges inte korrekt av sökresultatet.")
        entry["filter_atergivet"] = bool(industry_value and county_value)
        result = Counter()
        previous = set()
        now = datetime.now(ZoneInfo("Europe/Stockholm"))
        for page_no in range(1, 101):
            links = page.locator("#posting-results a[href*='id=']")
            if not links.count():
                main = page.locator("main")
                text = clean(main.inner_text()) if main.count() == 1 else ""
                result_container = page.locator("#posting-results")
                entry["resultatbehallare_finns"] = bool(result_container.count())
                # A nonempty table without detail links may indicate schema drift.
                candidate_rows = page.locator("#posting-results tbody tr").evaluate_all(
                    "(rows) => rows.filter(r => r.querySelectorAll('td').length >= 3).length"
                )
                entry["nolltyp"] = classify_empty(
                    page_no, text, entry["filter_atergivet"],
                    page.locator("#posting-search-form").count() == 1, candidate_rows
                )
                print(f"Tomt urval {self.searches}: {entry['nolltyp']}; "
                      f"filter återgivet={entry['filter_atergivet']}", flush=True)
                break
            rows = scrape_current_page(page, now.date().isoformat(),
                                       now.strftime("%H:%M:%S%z"), municipality, page_no)
            keys = tuple(record_key(row) for row in rows)
            if not keys or len(keys) != links.count():
                raise AuditError("Antalet parsade rader avviker från antalet detaljlänkar.")
            if keys in previous:
                raise AuditError("Upprepad resultatsida; avbryter för att undvika dubbelräkning.")
            previous.add(keys)
            result.update(keys)
            time.sleep(self.delay)
            if not click_next(page):
                break
        else:
            raise AuditError("Resultatet nådde sidgränsen innan pagineringen avslutades.")
        entry.update(describe(result), status="klar")
        print(f"Sökning {self.searches}: {municipality}, {len(codes)} branschvärden, "
              f"{sum(result.values())} registreringar, {workers(result)} arbetstagare", flush=True)
        return result


def audit_municipality(municipality, codes, search, report, options):
    query = lambda values: search(municipality, values)
    baseline = query(codes)
    report["baslinje"] = describe(baseline)
    if not baseline:
        raise AuditError("Den ordinarie totalsökningen är tom; kontroll krävs.")
    leaves = {}
    partition(codes, baseline, query, leaves, report["delningskontroller"])
    # The source shows ongoing postings; check for changes during the audit.
    final = query(codes)
    report["slutkontroll"] = {
        "baslinje_efter": describe(final),
        "saknas": describe(baseline - final),
        "extra": describe(final - baseline),
    }
    if baseline != final:
        raise AuditError("Totalsökningen förändrades under körningen; ny körning krävs.")
    combined = sum(leaves.values(), Counter())
    if combined != baseline:
        raise AuditError("Enskilda branscher stämmer inte mot baslinjen.")
    report["branschresultat"] = [
        {**options[code], **describe(leaves[code])} for code in codes
    ]
    report["klassificerat"] = describe(combined)
    missing_code = next(code for code in codes if options[code]["kod"] == "00")
    report["bransch_saknas_00"] = describe(leaves[missing_code])
    report["status"] = "avstamd"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("audit-output/industry-audit.json"))
    parser.add_argument("--max-searches", type=int, default=220)
    parser.add_argument("--delay", type=float, default=1.5)
    args = parser.parse_args()
    if not 1 <= args.max_searches <= 400 or args.delay < 1:
        parser.error("Anropsbudget 1–400, paus minst en sekund.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    report = {"start": datetime.now(ZoneInfo("Europe/Stockholm")).isoformat(),
              "status": "inledd", "sokningar": [], "kommuner": {}}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(locale="sv-SE", viewport={"width": 1440, "height": 1400})
                page.set_default_timeout(20000)
                options = read_options(page)
                codes = sorted(options, key=lambda value: options[value]["kod"])
                report["branscher"] = [options[code] for code in codes]
                live = LiveSearch(page, options, report, args.max_searches, args.delay)
                for municipality in MUNICIPALITIES:
                    municipal_report = {"status": "inledd", "delningskontroller": []}
                    report["kommuner"][municipality] = municipal_report
                    audit_municipality(municipality, codes, live.search, municipal_report, options)
                report["tomma_kandidater_avstamda"] = sum(
                    search.get("nolltyp") == "tom_kandidat_for_avstamning"
                    for search in report["sokningar"]
                )
                report["filter_atergivet_i_alla_sokningar"] = all(
                    search.get("filter_atergivet") for search in report["sokningar"]
                )
                if not report["filter_atergivet_i_alla_sokningar"]:
                    raise AuditError("Numerisk avstämning klar, men filteråtergivning behöver verifieras.")
                report["status"] = "godkand"
            finally:
                browser.close()
    except Exception as exc:
        report["status"] = "ej_godkand"
        # Do not log browser exception text, URLs, employer names or addresses.
        report["fel"] = str(exc) if isinstance(exc, AuditError) else type(exc).__name__
        print(f"Verifieringen ej godkänd: {report['fel']}", flush=True)
    finally:
        report["slut"] = datetime.now(ZoneInfo("Europe/Stockholm")).isoformat()
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Rapport: {args.out} ({report['status']})", flush=True)
    return 0 if report["status"] == "godkand" else 1


if __name__ == "__main__":
    raise SystemExit(main())
