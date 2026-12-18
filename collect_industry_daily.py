"""Daily verified industry mapping, separate from the ordinary posting snapshots."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, date
import hashlib
import io
import json
from pathlib import Path
import re
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright
from audit_industry_coverage import (
    AuditError, LiveSearch, MUNICIPALITIES, audit_with_retry, clean,
    identity_index, read_options, record_key,
)

ZONE = ZoneInfo("Europe/Stockholm")
FIELDS = ["SnapshotDate", "RowKey", "Kommun", "Registreringar", "Arbetstagare",
          "Branschkod", "Bransch", "Branschstatus", "BranschObserveradTid", "BranschReferens"]


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def csv_bytes(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=FIELDS, delimiter=";")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")


def parse_csv(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), delimiter=";"))


def key_hash(identity):
    # Compact join key. Frontend contract: UTF-8 SHA-256 of JSON.stringify
    # of the same normalized string array (no spaces between JSON elements).
    return sha256(json.dumps(list(identity), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def snapshot_identity(row):
    municipality = row.get("Kommun", "")
    if municipality not in MUNICIPALITIES:
        raise AuditError("Okänd kommun i det ordinarie dagsunderlaget.")
    quantity = re.sub(r"\s+", "", row.get("Arbetstagare", ""))
    if not quantity.isdecimal():
        raise AuditError("Ogiltigt arbetstagarantal i det ordinarie dagsunderlaget.")
    try:
        record = record_key(SimpleNamespace(**row))
        return key_hash(record[:-1]), True, int(quantity)
    except AuditError:
        # Keep unmatched rows and their workers in denominator, without assigning
        # an industry to a missing/unverifiable detail ID.
        identity = ("invalid", municipality, clean(row.get("DetailURL")),
                    clean(row.get("Arbetsgivare")), clean(row.get("Plats")))
        return key_hash(identity), False, int(quantity)


def snapshot_date(rows):
    dates = {row.get("SnapshotDate") for row in rows}
    if not rows or len(dates) != 1:
        raise AuditError("Det ordinarie dagsunderlaget saknar ett entydigt datum.")
    value = next(iter(dates))
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (ValueError, TypeError):
        raise AuditError("Ogiltigt datum i det ordinarie dagsunderlaget.") from None
    return value


def build_mapping(leaves, options, municipality_report):
    mapping = {}
    for value, records in leaves.items():
        branch = options[value]
        for identity in identity_index(records):
            k = key_hash(identity)
            if k in mapping:
                raise AuditError("En identitet förekommer i flera verifierade branscher.")
            mapping[k] = {
                "Branschkod": branch["kod"], "Bransch": branch["namn"],
                "BranschObserveradTid": municipality_report["referenstid"],
                "BranschReferens": municipality_report["referens"],
            }
    return mapping


def join_snapshot(rows, mapping):
    day = snapshot_date(rows)
    grouped = {}
    for row in rows:
        k, valid, workers = snapshot_identity(row)
        if k not in grouped:
            source = mapping.get(k) if valid else None
            if source:
                status = "bransch_saknas_kallan" if source["Branschkod"] == "00" else "verifierad"
            else:
                status = "ej_matchad" if valid else "saknar_verifierbar_identitet"
            grouped[k] = {
                "SnapshotDate": day, "RowKey": k, "Kommun": row["Kommun"],
                "Registreringar": 0, "Arbetstagare": 0,
                "Branschkod": "", "Bransch": "", "BranschObserveradTid": "", "BranschReferens": "",
                **(source or {}), "Branschstatus": status,
            }
        grouped[k]["Registreringar"] += 1
        grouped[k]["Arbetstagare"] += workers
    result = sorted(grouped.values(), key=lambda row: (row["Kommun"], row["RowKey"]))
    if sum(r["Registreringar"] for r in result) != len(rows):
        raise AuditError("Radantalet i dagsunderlaget förändrades vid koppling.")
    quantity = sum(snapshot_identity(row)[2] for row in rows)
    if sum(r["Arbetstagare"] for r in result) != quantity:
        raise AuditError("Arbetstagarantalet i dagsunderlaget förändrades vid koppling.")
    return result


def summarize(rows):
    result = {}
    for municipality in MUNICIPALITIES:
        current = [r for r in rows if r["Kommun"] == municipality]
        def totals(values):
            return {"registreringar": sum(int(r["Registreringar"]) for r in values),
                    "arbetstagare": sum(int(r["Arbetstagare"]) for r in values)}
        matched = [r for r in current if r["Branschstatus"] in {"verifierad", "bransch_saknas_kallan"}]
        known = [r for r in matched if r["Branschstatus"] == "verifierad"]
        missing = [r for r in matched if r["Branschstatus"] == "bransch_saknas_kallan"]
        unmatched = [r for r in current if r["Branschstatus"] in {"ej_matchad", "saknar_verifierbar_identitet"}]
        result[municipality] = {
            "totalt": totals(current), "matchat": totals(matched),
            "kand_bransch": totals(known), "bransch_saknas_00": totals(missing),
            "ej_matchat": totals(unmatched),
            "andel_matchade_arbetstagare": (round(totals(matched)["arbetstagare"] /
                totals(current)["arbetstagare"], 6) if totals(current)["arbetstagare"] else None),
        }
    return result


def historical_match_audit(path, mapping, current_date):
    """Estimate possible retrospective linkage, but never backfill a past code."""
    summary = defaultdict(Counter)
    skipped = 0
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream, delimiter=";"):
                day = row.get("SnapshotDate", "")
                if day == current_date:
                    continue
                try:
                    if date.fromisoformat(day).isoformat() != day or day > current_date:
                        raise ValueError
                    k, valid, qty = snapshot_identity(row)
                except (ValueError, TypeError, AuditError):
                    skipped += 1
                    continue
                bucket = summary[(day, row["Kommun"])]
                bucket["registreringar"] += 1
                bucket["arbetstagare"] += qty
                if valid and k in mapping:
                    bucket["mojliga_matchningar_registreringar"] += 1
                    bucket["mojliga_matchningar_arbetstagare"] += qty
    return {
        "observerad_branchtidpunkt": current_date,
        "metod": "Exakt gruppidentitet mot dagens verifierade källmapping. Kandidater, inte historiskt verifierade branscher.",
        "historiska_rader_med_ogiltigt_datum_eller_antal": skipped,
        "per_dag_kommun": [
            {"datum": day, "kommun": municipality, "registreringar": v["registreringar"],
             "arbetstagare": v["arbetstagare"],
             "mojliga_matchningar_registreringar": v["mojliga_matchningar_registreringar"],
             "mojliga_matchningar_arbetstagare": v["mojliga_matchningar_arbetstagare"]}
            for (day, municipality), v in sorted(summary.items())
        ],
    }


def read_hints(folder, seed):
    for path in (folder / "latest_quality.json", seed):
        if path.exists():
            obj = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(obj.get("aktiva_branscher"), dict):
                return obj["aktiva_branscher"]
    return {}


def live_mapping(hints, report, max_searches, delay):
    mapping, active = {}, {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="sv-SE", viewport={"width": 1440, "height": 1400})
            page.set_default_timeout(20000)
            options = read_options(page)
            codes = sorted(options, key=lambda val: options[val]["kod"])
            report["branscher"] = [options[code] for code in codes]
            live = LiveSearch(page, options, report, max_searches, delay)
            for municipality in MUNICIPALITIES:
                preferred = [value for value in codes if options[value]["kod"] in hints.get(municipality, [])]
                leaves = audit_with_retry(municipality, codes, live.search, options, report, live.search, preferred)
                current = build_mapping(leaves, options, report["kommuner"][municipality])
                if mapping.keys() & current.keys():
                    raise AuditError("Kopplingsnyckeln är inte entydig mellan kommuner.")
                mapping.update(current)
                active[municipality] = [options[value]["kod"] for value in codes if leaves[value]]
            if not all(s.get("filter_atergivet") for s in report["sokningar"]):
                raise AuditError("Filteråtergivningen är inte verifierad i alla sökningar.")
        finally:
            browser.close()
    return mapping, active


def assemble_history(folder, day, today_rows):
    result = []
    candidates = sorted((folder / "daily").glob("industry_*.csv"))
    for path in candidates:
        file_day = path.stem.removeprefix("industry_")
        if file_day == day:
            continue
        if file_day > day:
            raise AuditError("Nyare branschhistorik finns redan; avbryter äldre ersättning.")
        old = parse_csv(path.read_bytes())
        if snapshot_date(old) != file_day or set(old[0]) != set(FIELDS):
            raise AuditError("Tidigare branschfil har oväntat datum eller schema.")
        if len({r["RowKey"] for r in old}) != len(old):
            raise AuditError("Tidigare branschfil har dubbla kopplingsnycklar.")
        result.extend(old)
    result.extend(today_rows)
    return sorted(result, key=lambda r: (r["SnapshotDate"], r["Kommun"], r["RowKey"]))


def write_outputs(folder, day, rows, quality, historical):
    daily = csv_bytes(rows)
    history = csv_bytes(assemble_history(folder, day, rows))
    quality["branschfil_sha256"] = sha256(daily)
    outputs = {
        folder / "daily" / f"industry_{day}.csv": daily,
        folder / "daily" / f"quality_{day}.json": json_bytes(quality),
        folder / "latest.csv": daily,
        folder / "history.csv": history,
        folder / "latest_quality.json": json_bytes(quality),
        folder / "historical_match_audit.json": json_bytes(historical),
    }
    # Prepare every output before replacing; GitHub workflow commits only after
    # successful completion, so partial local writes cannot be published.
    for path, data in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_suffix(path.suffix + ".tmp").write_bytes(data)
    for path in outputs:
        path.with_suffix(path.suffix + ".tmp").replace(path)


def already_collected(folder, day, digest):
    quality = folder / "latest_quality.json"
    daily = folder / "daily" / f"industry_{day}.csv"
    if not quality.exists() or not daily.exists():
        return False
    q = json.loads(quality.read_text(encoding="utf-8"))
    return (q.get("datum") == day and q.get("ordinarie_fil_sha256") == digest
            and q.get("branschfil_sha256") == sha256(daily.read_bytes())
            and (folder / "latest.csv").exists()
            and sha256((folder / "latest.csv").read_bytes()) == q.get("branschfil_sha256")
            and all((folder / filename).exists() for filename in
                    ("latest.csv", "history.csv", "historical_match_audit.json")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--seed", type=Path, default=Path("industry_seed.json"))
    parser.add_argument("--report", type=Path, default=Path("audit-output/daily-industry.json"))
    parser.add_argument("--max-searches", type=int, default=300)
    parser.add_argument("--delay", type=float, default=1.5)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.max_searches <= 400 or args.delay < 1:
        parser.error("Anropsbudget 1–400, paus minst en sekund.")
    folder = args.data / "industry"
    report = {"start": datetime.now(ZONE).isoformat(), "status": "inledd", "sokningar": [], "kommuner": {}}
    try:
        source = args.data / "latest.csv"
        raw = source.read_bytes()
        digest = sha256(raw)
        rows = parse_csv(raw)
        day = snapshot_date(rows)
        report.update(datum=day, ordinarie_fil_sha256=digest)
        if day != datetime.now(ZONE).date().isoformat():
            report["status"] = "hoppad_inaktuell_ordinarie_fil"
        elif not args.force and already_collected(folder, day, digest):
            report["status"] = "hoppad_redan_insamlad"
        else:
            mapping, active = live_mapping(read_hints(folder, args.seed), report, args.max_searches, args.delay)
            joined = join_snapshot(rows, mapping)
            coverage = summarize(joined)
            report["daglig_matchning"] = coverage
            for values in coverage.values():
                if values["totalt"]["registreringar"] and not values["matchat"]["registreringar"]:
                    raise AuditError("Ingen matchad identitet i en kommun med ordinarie registreringar.")
            quality = {
                "datum": day, "ordinarie_fil_sha256": digest,
                "status": ("avstamd_delvis_branchtackning" if any(
                    c["ej_matchat"]["registreringar"] for c in coverage.values())
                           else "avstamd_full_matchning"),
                "aktiva_branscher": active, "tackning": coverage,
                "kallreferenser": {m: {"typ": c["referens"], "tid": c["referenstid"],
                                        "status": c["status"], "klassificerat": c["klassificerat"]}
                                   for m, c in report["kommuner"].items()},
                "metod": "Bransch observerad vid separat dagsinsamling; antal från ordinarie snapshot. Ej matchade har ingen branschkod.",
            }
            historical = historical_match_audit(args.data / "history.csv", mapping, day)
            report["historiska_kandidater"] = {
                "dag_kommuner": len(historical["per_dag_kommun"]),
                "registreringar": sum(r["registreringar"] for r in historical["per_dag_kommun"]),
                "mojliga_matchningar": sum(r["mojliga_matchningar_registreringar"] for r in historical["per_dag_kommun"]),
            }
            if sha256(source.read_bytes()) != digest:
                raise AuditError("Ordinarie dagsfil ändrades under insamlingen.")
            if not args.dry_run:
                write_outputs(folder, day, joined, quality, historical)
            report["status"] = "godkand_torrkorning" if args.dry_run else "godkand"
    except Exception as exc:
        report["status"] = "ej_godkand"
        report["fel"] = str(exc) if isinstance(exc, AuditError) else type(exc).__name__
        print(f"Branschinsamling stoppad: {report['fel']}", flush=True)
    finally:
        report["slut"] = datetime.now(ZONE).isoformat()
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_bytes(json_bytes(report))
        print(f"Branschinsamling: {report['status']}", flush=True)
    return 1 if report["status"] == "ej_godkand" else 0


if __name__ == "__main__":
    raise SystemExit(main())
