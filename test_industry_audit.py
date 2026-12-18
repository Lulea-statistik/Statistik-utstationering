"""Synthetic tests; no HTTP access required."""
import unittest
from collections import Counter
from types import SimpleNamespace
from audit_industry_coverage import AuditError, MembershipChanged, LiveSearch, audit_municipality, audit_with_retry, partition, record_key, ZERO, classify_empty, choose_pagination_result, duplicate_stats

def row(id, workers):
    return ("Luleå", id, "Exempel AB", "Exempelväg", workers)

class AuditTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = row("A", 10), row("B", 3)
        self.codes = ["00", "01", "02", "03"]
        self.options = {c: {"kod": c, "namn": "Exempel"} for c in self.codes}
        self.by_code = {"00": Counter(), "01": Counter({self.a: 1}),
                        "02": Counter(), "03": Counter({self.b: 1})}
    def query(self, codes):
        return sum((self.by_code[c] for c in codes), Counter())
    def test_exact_partition(self):
        report, leaves = [], {}
        partition(self.codes, self.query(self.codes), self.query, leaves, report)
        self.assertEqual(leaves, self.by_code)
        self.assertTrue(all(not r["saknas"]["registreringar"] for r in report))
    def test_overlap_rejected(self):
        with self.assertRaises(AuditError):
            partition(["01", "03"], Counter({self.a: 2}),
                      lambda _: Counter({self.a: 1}), {}, [])
    def test_missing_rejected(self):
        with self.assertRaises(AuditError):
            partition(["01", "03"], Counter({self.a: 1, self.b: 1}),
                      lambda _: Counter(), {}, [])
    def test_extra_rejected(self):
        with self.assertRaises(AuditError):
            partition(["01", "03"], Counter({self.a: 1}),
                      lambda c: Counter({self.a if c == ["01"] else self.b: 1}), {}, [])
    def test_empty_tree_no_queries(self):
        leaves = {}
        partition(self.codes, Counter(), lambda _: self.fail("Unexpected query"), leaves, [])
        self.assertEqual(leaves, {c: Counter() for c in self.codes})
    def test_stable_baseline_and_totals(self):
        report = {"delningskontroller": []}
        audit_municipality("Luleå", self.codes, lambda _, codes: self.query(codes),
                           report, self.options)
        self.assertEqual(report["status"], "avstamd")
        self.assertEqual(report["klassificerat"], {"registreringar": 2, "arbetstagare": 13})
        self.assertEqual(report["bransch_saknas_00"]["registreringar"], 0)
    def test_changed_baseline_rejected(self):
        queries = 0
        def search(_, codes):
            nonlocal queries
            if codes == self.codes:
                queries += 1
                if queries == 2:
                    return Counter({self.a: 1})
            return self.query(codes)
        with self.assertRaises(AuditError):
            audit_municipality("Luleå", self.codes, search,
                               {"delningskontroller": []}, self.options)
    def test_identity_change_in_workers_not_membership(self):
        # Same registration, changed worker count from 10 to 12.
        newer_a = row("A", 12)
        baseline = Counter({self.a: 1, self.b: 1})
        leaves = {}
        checks = []
        partition(["01", "03"], baseline,
                  lambda c: Counter({newer_a if c == ["01"] else self.b: 1}),
                  leaves, checks)
        self.assertEqual(checks[0]["andrat_antal"], 1)
        self.assertEqual(checks[0]["netto_antalsforandring"], 2)
        self.assertEqual(checks[0]["saknade_identiteter"], 0)

    def test_overlap_with_different_worker_count_rejected(self):
        with self.assertRaises(AuditError):
            partition(["01", "03"], Counter({self.a: 1, self.b: 1}),
                      lambda c: Counter({self.a if c == ["01"] else row("A", 12): 1}),
                      {}, [])

    def test_final_reference_counts_are_used(self):
        # Source counts vary between queries; all identities remain the same.
        queries = 0
        def search(_, codes):
            nonlocal queries
            if codes == self.codes:
                queries += 1
                return Counter({row("A", 10 if queries == 1 else 15): 1, self.b: 1})
            return sum((Counter({row("A", 12): 1}) if c == "01" else self.by_code[c]
                        for c in codes), Counter())
        report = {"delningskontroller": []}
        audit_municipality("Luleå", self.codes, search, report, self.options)
        self.assertEqual(report["klassificerat"]["arbetstagare"], 18)
        self.assertEqual(report["antal_vid_branschvisa_sokningar"]["arbetstagare"], 15)
        self.assertEqual(report["branschresultat"][1]["arbetstagare"], 15)
        self.assertIn("med_antalsvariation", report["numerisk_status"])

    def test_same_total_wrong_identity_rejected(self):
        with self.assertRaises(AuditError):
            partition(["01", "03"], Counter({self.a: 1, self.b: 1}),
                      lambda c: Counter({row("C", 10) if c == ["01"] else self.b: 1}), {}, [])

    def test_ambiguous_identity_rejected(self):
        with self.assertRaises(AuditError):
            partition(["01", "03"], Counter({self.a: 1, row("A", 12): 1}),
                      lambda c: Counter({self.a if c == ["01"] else row("A", 12): 1}), {}, [])

    def test_retry_after_membership_drift(self):
        calls = 0
        def search(_, codes):
            nonlocal calls
            calls += 1
            if calls == 2:
                return Counter()
            return self.query(codes)
        report = {"kommuner": {}}
        audit_with_retry("Luleå", self.codes, search, self.options, report)
        actual = report["kommuner"]["Luleå"]
        self.assertEqual(actual["forsok"], 2)
        self.assertEqual(actual["tidigare_forsok"][0]["status"], "ej_avstamd")
        self.assertEqual(actual["klassificerat"]["arbetstagare"], 13)

    def test_repeated_identity_within_one_industry(self):
        same = row("A", 12)
        self.by_code["01"] = Counter({self.a: 1, same: 1})
        report = {"delningskontroller": []}
        audit_municipality("Luleå", self.codes, lambda _, codes: self.query(codes),
                           report, self.options)
        self.assertEqual(report["klassificerat"], {"registreringar": 3, "arbetstagare": 25})
        self.assertEqual(report["branschresultat"][1]["registreringar"], 2)
        self.assertEqual(report["slutbaslinje_identiteter"]["upprepade_identiteter"], 1)

    def test_exact_duplicate_occurrence_preserved_and_flagged(self):
        self.by_code["01"] = Counter({self.a: 2})
        report = {"delningskontroller": []}
        audit_municipality("Luleå", self.codes, lambda _, codes: self.query(codes),
                           report, self.options)
        self.assertEqual(report["klassificerat"]["arbetstagare"], 23)
        self.assertEqual(report["slutbaslinje_identiteter"]["exakta_dubblettrader"], 1)

    def test_missing_occurrence_rejected(self):
        with self.assertRaises(AuditError):
            partition(["01", "03"], Counter({self.a: 2, self.b: 1}),
                      lambda c: Counter({self.a if c == ["01"] else self.b: 1}), {}, [])

    def test_pagination_requires_matching_identity_and_multiplicity(self):
        first = Counter({self.a: 2, self.b: 1})
        second = Counter({self.a: 1, self.b: 2})
        third = Counter({row("A", 12): 1, self.b: 2})
        self.assertIsNone(choose_pagination_result([first, second]))
        self.assertEqual(choose_pagination_result([first, second, third]), 2)
        self.assertEqual(duplicate_stats(first)["upprepade_identiteter"], 1)

    def test_target_search_rejects_repeated_wrong_majority(self):
        target = Counter({self.a: 1, self.b: 1})
        wrong = Counter({self.a: 2})
        live = LiveSearch(None, {}, {}, 20, 1)
        sequence = iter([(wrong, 1), (wrong, 1), (target, 0)])
        def once(*args):
            result, repeat = next(sequence)
            return result, {"identiteter_over_sidgranser": repeat, "sidstorlek": 50}, [50, 20]
        live._search_once = once
        self.assertEqual(live.search("Luleå", self.codes, target), target)

    def test_untargeted_prefers_clean_candidate(self):
        target = Counter({self.a: 1, self.b: 1})
        wrong = Counter({self.a: 2})
        live = LiveSearch(None, {}, {}, 20, 1)
        sequence = iter([(wrong, 1), (target, 0)])
        def once(*args):
            result, repeat = next(sequence)
            return result, {"identiteter_over_sidgranser": repeat, "sidstorlek": 50}, [50, 20]
        live._search_once = once
        self.assertEqual(live.search("Luleå", self.codes), target)

    def test_targeted_sibling_repair(self):
        parent = Counter({self.a: 1, self.b: 1})
        leaves, checks = {}, []
        partition(["01", "03"], parent,
                  lambda c: Counter({self.a: 1}) if c == ["01"] else Counter(),
                  leaves, checks, lambda c, expected: Counter({self.b: 1}))
        self.assertTrue(checks[0]["riktad_omkontroll"])
        self.assertEqual(sum(leaves.values(), Counter()), parent)

    def test_verified_start_snapshot_retained_after_targeted_final_failure(self):
        report = {"delningskontroller": []}
        def reference_search(_, codes, expected):
            raise MembershipChanged("Instabil paginering")
        audit_municipality("Luleå", self.codes, lambda _, codes: self.query(codes),
                           report, self.options, reference_search)
        self.assertEqual(report["status"], "avstamd_startreferens")
        self.assertEqual(report["slutkontroll"]["status"], "ej_avstamd")
        self.assertEqual(report["klassificerat"]["arbetstagare"], 13)
        self.assertEqual(report["startavstamning"]["status"], "exakt_avstamd")

    def test_key_ignores_filter_url_and_preserves_address_and_count(self):
        r = SimpleNamespace(DetailURL="https://www.av.se/search?id=01234567-aaaa-bbbb-cccc-0123456789ab&E=1",
                            Arbetsgivare="Exempel AB", Plats="Exempelväg", Kommun="Luleå", Arbetstagare="1 000")
        key = record_key(r)
        self.assertEqual(key[-1], 1000)
        r.DetailURL = r.DetailURL.replace("E=1", "E=2")
        self.assertEqual(record_key(r), key)
        r.Plats = "Annan adress"
        self.assertNotEqual(record_key(r), key)
        r.Arbetstagare = "okänt"
        with self.assertRaises(AuditError):
            record_key(r)
    def test_empty_with_exact_echo_is_provisional(self):
        self.assertEqual(classify_empty(1, "", True, True, 0), "tom_kandidat_for_avstamning")
        self.assertEqual(classify_empty(1, "Inga träffar", True, True, 0), "uttrycklig_nolltraff")
        for args in [(1, "", False, True, 0), (1, "", True, False, 0),
                     (2, "", True, True, 0), (1, "", True, True, 1)]:
            with self.assertRaises(AuditError):
                classify_empty(*args)
    def test_empty_candidate_requires_sibling_to_cover_parent(self):
        parent = Counter({self.a: 1})
        leaves = {}
        partition(["01", "03"], parent, lambda c: parent if c == ["01"] else Counter(),
                  leaves, [])
        self.assertEqual(leaves["03"], Counter())
        with self.assertRaises(AuditError):
            partition(["01", "03"], parent, lambda _: Counter(), {}, [])
    def test_zero_sentence(self):
        self.assertIsNotNone(ZERO.search("Din sökning gav inga träffar."))
        self.assertIsNotNone(ZERO.search("0 resultat"))
        self.assertIsNone(ZERO.search("50 resultat"))

if __name__ == "__main__":
    unittest.main()
