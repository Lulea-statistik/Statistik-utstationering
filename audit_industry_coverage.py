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


class MembershipChanged(AuditError):
    """The live set differs between requests; one new attempt may help."""


def identity_index(records):
    """Group source rows by identity, retaining every occurrence and quantity."""
    result = {}
    for key, n in records.items():
        result.setdefault(key[:-1], Counter())[key] += n
    return result


def membership_counts(records):
    return Counter({identity: sum(group.values())
                    for identity, group in identity_index(records).items()})


def duplicate_stats(records):
    counts = membership_counts(records)
    return {
        "unika_gruppidentiteter": len(counts),
        "upprepade_identiteter": sum(n > 1 for n in counts.values()),
        "extra_forekomster_i_upprepade_identiteter": sum(n - 1 for n in counts.values()),
        "exakta_dubblettrader": sum(n - 1 for n in records.values()),
    }


def compare_membership(before, after):
    a, b = identity_index(before), identity_index(after)
    ak, bk = membership_counts(before), membership_counts(after)
    shared = a.keys() & b.keys()
    return {
        "saknade_identiteter": len(a.keys() - b.keys()),
        "extra_identiteter": len(b.keys() - a.keys()),
        "saknade_forekomster": sum((ak - bk).values()),
        "extra_forekomster": sum((bk - ak).values()),
        "andrat_antal": sum(a[k] != b[k] for k in shared if ak[k] == bk[k]),
        "netto_antalsforandring": sum(workers(b[k]) - workers(a[k]) for k in shared if ak[k] == bk[k]),
    }


def choose_pagination_result(observations):
    """Use latest of two matching identity multisets, never merely similar totals."""
    if len(observations) < 2:
        return None
    latest = membership_counts(observations[-1])
    if any(membership_counts(previous) == latest for previous in observations[:-1]):
        return len(observations) - 1
    return None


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
    """Recursively split nonempty groups; require an exact disjoint identity union."""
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
    parent_index = identity_index(parent)
    left_index, right_index = identity_index(left), identity_index(right)
    overlap_ids = left_index.keys() & right_index.keys()
    union_ids = left_index.keys() | right_index.keys()
    missing_ids, extra_ids = parent_index.keys() - union_ids, union_ids - parent_index.keys()
    missing, extra = parent - union, union - parent
    check = {
        "vanster": list(left_codes), "hoger": list(right_codes),
        "foralder": describe(parent), "vanster_resultat": describe(left),
        "hoger_resultat": describe(right), "saknas": describe(missing),
        "extra": describe(extra), "overlapp": describe(left & right),
        "saknade_identiteter": len(missing_ids), "extra_identiteter": len(extra_ids),
        "overlappande_identiteter": len(overlap_ids),
    }
    checks.append(check)
    change = compare_membership(parent, union)
    check.update(change)
    check["upprepade_identiteter_foralder"] = duplicate_stats(parent)["upprepade_identiteter"]
    check["upprepade_identiteter_barn"] = duplicate_stats(union)["upprepade_identiteter"]
    if overlap_ids:
        raise AuditError("Samma registreringsidentitet förekommer i flera branschgrupper.")
    if change["saknade_forekomster"] or change["extra_forekomster"]:
        raise MembershipChanged("Registreringsidentiteter eller radmultiplicitet stämmer inte vid delning.")
    check["antal_avviker"] = bool(change["andrat_antal"])
    if check["antal_avviker"]:
        print(f"Antal varierade i {change['andrat_antal']} identiska registreringar; "
              f"netto {change['netto_antalsforandring']:+d} arbetstagare. "
              "Referensantal hämtas från slutsökningen.", flush=True)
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
        first, entry, sizes = self._search_once(municipality, codes)
        if not entry["identiteter_over_sidgranser"]:
            return first
        # The same identity can legitimately span pages; it may also be an
        # unstable sort/page boundary. Verify independently with a smaller size.
        observations, entries = [first], [entry]
        alternatives = [size for size in sizes if size != entry["sidstorlek"]]
        for size in (alternatives + [entry["sidstorlek"]] * 2)[:2]:
            result, next_entry, _ = self._search_once(municipality, codes, size)
            observations.append(result)
            entries.append(next_entry)
            selected = choose_pagination_result(observations)
            if selected is not None:
                for i, item in enumerate(entries):
                    item["paginering_verifierad"] = i == selected
                print(f"Paginering avstämd mellan två sökningar ({municipality}).", flush=True)
                return observations[selected]
        raise MembershipChanged("Pagineringen gav inte två överensstämmande radidentitetsmängder.")

    def _search_once(self, municipality, codes, page_size=None):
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
        sizes = sorted({int(x) for x in page.locator("#SelectedHitsPerPage option").evaluate_all(
            "(options)=>options.map(o=>o.value.trim())"
        ) if x.isdecimal() and int(x) > 0}, reverse=True)
        if not sizes:
            raise AuditError("Inga giltiga sidstorlekar i sökformuläret.")
        size = sizes[0] if page_size is None else page_size
        if size not in sizes:
            raise AuditError("Begärd sidstorlek saknas i formuläret.")
        page.locator("#SelectedHitsPerPage").select_option(value=str(size))
        entry["sidstorlek"] = size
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
        seen_identities, cross_page_identities = set(), set()
        page_counts = []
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
            ids = {key[:-1] for key in keys}
            cross_page_identities.update(seen_identities & ids)
            seen_identities.update(ids)
            page_counts.append(len(keys))
            result.update(keys)
            time.sleep(self.delay)
            if not click_next(page):
                break
        else:
            raise AuditError("Resultatet nådde sidgränsen innan pagineringen avslutades.")
        entry.update(describe(result), **duplicate_stats(result), status="klar",
                     sidor=page_counts, identiteter_over_sidgranser=len(cross_page_identities))
        print(f"Sökning {self.searches}: {municipality}, {len(codes)} branschvärden, "
              f"{sum(result.values())} registreringar, {workers(result)} arbetstagare; "
              f"upprepade identiteter={entry['upprepade_identiteter']}, "
              f"över sidgränser={entry['identiteter_over_sidgranser']}", flush=True)
        return result, entry, sizes


def audit_municipality(municipality, codes, search, report, options):
    query = lambda values: search(municipality, values)
    baseline = query(codes)
    report["baslinje"] = describe(baseline)
    report["baslinje_identiteter"] = duplicate_stats(baseline)
    if not baseline:
        raise AuditError("Den ordinarie totalsökningen är tom; kontroll krävs.")
    leaves = {}
    partition(codes, baseline, query, leaves, report["delningskontroller"])
    # Separate identity coverage from worker-count changes in the live source.
    final = query(codes)
    change = compare_membership(baseline, final)
    report["slutkontroll"] = {
        "baslinje_efter": describe(final),
        "saknas": describe(baseline - final),
        "extra": describe(final - baseline),
        **change,
    }
    if change["saknade_forekomster"] or change["extra_forekomster"]:
        raise MembershipChanged("Registreringsidentiteter eller radmultiplicitet förändrades i totalsökningen.")
    combined = sum(leaves.values(), Counter())
    final_index = identity_index(final)
    if membership_counts(final) != membership_counts(combined):
        raise MembershipChanged("Enskilda branschers identiteter och radmultiplicitet stämmer inte mot slutsökningen.")
    # Use one common source snapshot for all employee counts. Never add counts
    # observed at different times across individual industry requests.
    reference_leaves = {
        code: sum((final_index[identity] for identity in identity_index(leaves[code])), Counter())
        for code in codes
    }
    normalized = sum(reference_leaves.values(), Counter())
    if normalized != final:
        raise AuditError("Branschresultatet stämmer inte exakt mot slutsökningens antal.")
    report["branschresultat"] = [
        {**options[code], **describe(reference_leaves[code]),
         "observerat_vid_branschsokning": describe(leaves[code])}
        for code in codes
    ]
    report["klassificerat"] = describe(normalized)
    report["slutbaslinje_identiteter"] = duplicate_stats(final)
    report["antal_vid_branschvisa_sokningar"] = describe(combined)
    report["antal_jamfort_med_referens"] = compare_membership(combined, final)
    report["antalsvariation_vid_delning"] = sum(
        check.get("andrat_antal", 0) for check in report["delningskontroller"]
    )
    count_changed = (
        bool(change["andrat_antal"]) or bool(report["antalsvariation_vid_delning"]) or
        bool(report["antal_jamfort_med_referens"]["andrat_antal"])
    )
    report["numerisk_status"] = ("avstamd_mot_gemensam_slutbaslinje_med_antalsvariation"
                                 if count_changed else "exakt_avstamd_utan_antalsvariation")
    missing_code = next(code for code in codes if options[code]["kod"] == "00")
    report["bransch_saknas_00"] = describe(reference_leaves[missing_code])
    report["status"] = "avstamd"


def audit_with_retry(municipality, codes, search, options, report):
    # Retry only identity-set mismatch; parser errors and actual overlaps are
    # not transient by assumption. Preserve the first attempt for diagnosis.
    previous = []
    for attempt in range(1, 3):
        current = {"status": "inledd", "delningskontroller": [], "forsok": attempt}
        report["kommuner"][municipality] = current
        if previous:
            current["tidigare_forsok"] = previous.copy()
        try:
            audit_municipality(municipality, codes, search, current, options)
            return
        except MembershipChanged as exc:
            current["status"] = "ej_avstamd"
            current["fel"] = str(exc)
            if attempt == 2:
                raise
            previous.append(current)
            print(f"{municipality}: identitetsavvikelse; gör en ny kommunvis avstämning.", flush=True)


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
                    audit_with_retry(municipality, codes, live.search, options, report)
                report["tomma_kandidater_observerade"] = sum(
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
