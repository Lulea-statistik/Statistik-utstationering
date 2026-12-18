"""Synthetic tests for daily industry integration and historic candidate audit."""
from collections import Counter
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_industry_coverage import AuditError, partition_with_preferred
from collect_industry_daily import (
    join_snapshot, snapshot_identity, summarize, write_outputs, already_collected,
    parse_csv, historical_match_audit, build_mapping,
)

DAY = "2026-12-18"
ID_A = "01234567-aaaa-bbbb-cccc-0123456789ab"
ID_B = "11234567-aaaa-bbbb-cccc-0123456789ab"
ID_C = "21234567-aaaa-bbbb-cccc-0123456789ab"


def row(id=ID_A, qty="10", day=DAY, municipality="Luleå", place="Exempelväg 1"):
    return {"SnapshotDate": day, "Arbetsgivare": "Exempel AB", "Plats": place,
            "Arbetstagare": qty, "Kommun": municipality,
            "DetailURL": "https://www.av.se/search?id=" + id if id else ""}


def src(code="43"):
    return {"Branschkod": code, "Bransch": "Exempelbransch" if code != "00" else "Bransch saknas",
            "BranschObserveradTid": DAY + "T08:30:00+01:00", "BranschReferens": "slutbaslinje"}


class DailyTests(unittest.TestCase):
    def test_join_preserves_raw_totals_and_00_distinction(self):
        rows = [row(), row(ID_B, "5"), row(ID_C, "3"), row("", "2")]
        mapping = {snapshot_identity(rows[0])[0]: src(), snapshot_identity(rows[1])[0]: src("00")}
        joined = join_snapshot(rows, mapping)
        report = summarize(joined)["Luleå"]
        self.assertEqual(report["totalt"], {"registreringar": 4, "arbetstagare": 20})
        self.assertEqual(report["matchat"]["arbetstagare"], 15)
        self.assertEqual(report["kand_bransch"]["arbetstagare"], 10)
        self.assertEqual(report["bransch_saknas_00"]["arbetstagare"], 5)
        self.assertEqual(report["ej_matchat"]["arbetstagare"], 5)
        self.assertEqual({r["Branschkod"] for r in joined if r["Branschstatus"] == "ej_matchad"}, {""})

    def test_identity_ignores_quantity_url_filter_not_address_or_municipality(self):
        original = row()
        changed = {**original, "Arbetstagare": "12", "DetailURL": original["DetailURL"] + "&E=1"}
        self.assertEqual(snapshot_identity(original)[0], snapshot_identity(changed)[0])
        self.assertNotEqual(snapshot_identity(original)[0], snapshot_identity(row(place="Annan väg"))[0])
        self.assertNotEqual(snapshot_identity(original)[0], snapshot_identity(row(municipality="Boden"))[0])

    def test_repeated_identity_preserves_all_original_occurrences(self):
        first = row()
        joined = join_snapshot([first, row(qty="8")], {snapshot_identity(first)[0]: src()})
        self.assertEqual(len(joined), 1)
        self.assertEqual(joined[0]["Registreringar"], 2)
        self.assertEqual(joined[0]["Arbetstagare"], 18)

    def test_mixed_dates_and_invalid_quantity_rejected(self):
        with self.assertRaises(AuditError):
            join_snapshot([row(), row(day="2026-12-17")], {})
        with self.assertRaises(AuditError):
            join_snapshot([row(qty="okänt")], {})

    def test_source_mapping_rejects_duplicate_sector(self):
        key = ("Luleå", ID_A, "Exempel AB", "Exempelväg 1", 10)
        leaves = {"a": Counter({key: 1}), "b": Counter({key: 1})}
        options = {"a": {"kod": "01", "namn": "Exempel"}, "b": {"kod": "02", "namn": "Exempel 2"}}
        with self.assertRaises(AuditError):
            build_mapping(leaves, options, {"referenstid": DAY, "referens": "slutbaslinje"})

    def test_history_candidates_not_backfilled(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "history.csv"
            rows = [row(day="2026-12-17"), row(ID_B, day="2026-12-17"), row()]
            with path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter=";")
                writer.writeheader()
                writer.writerows(rows)
            before = path.read_bytes()
            audit = historical_match_audit(path, {snapshot_identity(rows[0])[0]: src()}, DAY)
            self.assertEqual(audit["per_dag_kommun"][0]["mojliga_matchningar_registreringar"], 1)
            self.assertEqual(audit["per_dag_kommun"][0]["registreringar"], 2)
            self.assertEqual(path.read_bytes(), before)
            self.assertNotIn("Branschkod", json.dumps(audit))

    def test_daily_upsert_idempotent_and_preserves_previous_days(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            a = row(day="2026-12-17")
            b = row()
            m = {snapshot_identity(a)[0]: src()}
            write_outputs(folder, "2026-12-17", join_snapshot([a], m),
                          {"datum": "2026-12-17", "ordinarie_fil_sha256": "a"}, {})
            write_outputs(folder, DAY, join_snapshot([b], m),
                          {"datum": DAY, "ordinarie_fil_sha256": "b"}, {})
            self.assertTrue(already_collected(folder, DAY, "b"))
            self.assertFalse(already_collected(folder, DAY, "changed"))
            write_outputs(folder, DAY, join_snapshot([row(qty="5")], m),
                          {"datum": DAY, "ordinarie_fil_sha256": "changed"}, {})
            history = parse_csv((folder / "history.csv").read_bytes())
            self.assertEqual([r["SnapshotDate"] for r in history], ["2026-12-17", DAY])
            self.assertEqual([r["Arbetstagare"] for r in history], ["10", "5"])
            self.assertTrue(already_collected(folder, DAY, "changed"))

    def test_preferred_codes_still_find_new_active_industry(self):
        a = ("Luleå", ID_A, "Exempel", "A", 10)
        b = ("Luleå", ID_B, "Exempel", "B", 3)
        rows = {"00": Counter(), "01": Counter({a: 1}), "02": Counter({b: 1}), "03": Counter()}
        query = lambda values: sum((rows[c] for c in values), Counter())
        leaves, checks = {}, []
        partition_with_preferred(list(rows), query(list(rows)), query, leaves, checks,
                                 lambda values, expected: query(values), ["01"])
        self.assertEqual(leaves, rows)
        self.assertEqual(checks[0]["metod"], "prioriterade_och_rest")

    def test_preferred_rejects_overlap(self):
        a = ("Luleå", ID_A, "Exempel", "A", 10)
        with self.assertRaises(AuditError):
            partition_with_preferred(["01", "02"], Counter({a: 2}),
                                     lambda _: Counter({a: 1}), {}, [], None, ["01", "02"])


if __name__ == "__main__":
    unittest.main()
