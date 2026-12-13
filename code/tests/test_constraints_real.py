"""P1.2 constraint intelligence against the real (read-only) kickoff dataset.

Pins come from the dataset itself and the P1.2 investigation (case_55 zero
outcomes, shared caps, blocks, finance terms, dual gate, worst case); the
sample check only asserts that no worked sample allocation funds a candidate
this layer rejects or holds. These are regression pins, not hand-made labels.
"""
import collections
import csv
import json
import os
import sys
import unittest
from decimal import Decimal

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
sys.path.insert(0, CODE)

from campaign_agent.allocation.constraints import Outcome, Verdict, evaluate  # noqa: E402
from campaign_agent.dataset import DEFAULT_DATASET_DIR, Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402

DS = ALL = None


def setUpModule():
    global DS, ALL
    DS = Dataset.from_dir()
    ALL = {c: evaluate(DS, build_case_evidence(DS, c)) for c in DS.requests}


def verdicts(case_id):
    return {d.candidate_id: (d.verdict, d.reasons) for d in ALL[case_id].decisions}


def result(case_id, cid, constraint):
    return [r for r in ALL[case_id].decision(cid).results if r.constraint == constraint][0]


class Case55ZeroOutcomes(unittest.TestCase):
    def test_zero_rejects_on_primary_only_and_secondary_stays_measured(self):
        v = verdicts("case_55")
        self.assertEqual(v["ad_46@scope_338"], (Verdict.REJECTED, ("outcome_measured_zero",)))
        sec = result("case_55", "ad_46@scope_338", "secondary_threshold")
        self.assertEqual((sec.outcome, sec.reason), (Outcome.PASS, "secondary_meets_limit"))
        self.assertIn(("numerator", "40"), sec.values)
        self.assertIn(("denominator", "725"), sec.values)
        self.assertEqual(v["ad_47@scope_338"], (Verdict.ELIGIBLE, ()))

    def test_followup_condition_met_here_and_not_in_late_publication_twin(self):
        reasons = lambda c: [r.reason for r in ALL[c].case_results if r.constraint == "followup_condition"]
        self.assertEqual(reasons("case_55"), ["followup_condition_met"])
        self.assertEqual(reasons("case_260"), ["followup_condition_not_met"])
        self.assertEqual(verdicts("case_260")["ad_46@scope_457"][1], ("outcome_pending",))

    def test_ineligible_scope_never_a_candidate(self):
        self.assertNotIn("ad_46@scope_339", verdicts("case_55"))


class RealConstraintShapes(unittest.TestCase):
    def test_case_82_shared_cap_uses_latest_in_force_value(self):
        shared = [c for c in ALL["case_82"].caps if c.kind == "shared"]
        self.assertEqual([(c.amount_usd, c.members) for c in shared],
                         [(Decimal("110"), ("ad_135@scope_1381", "ad_136@scope_1382"))])

    def test_case_54_indivisible_blocks(self):
        st = ALL["case_54"].structures
        self.assertEqual([(s.kind, s.at_most) for s in st], [("indivisible_blocks", 1)])
        self.assertEqual([(o.candidate_id, o.price_usd) for o in st[0].options],
                         [("ad_41@scope_336", Decimal("150")), ("ad_42@scope_336", Decimal("71"))])

    def test_case_59_alternatives_and_signed_contribution_minus_incentive(self):
        cc = ALL["case_59"]
        self.assertEqual([(s.kind, s.require_positive_net) for s in cc.structures],
                         [("full_budget_alternatives", True)])
        self.assertEqual({v.candidate_id: v.net_per_outcome_usd for v in cc.value_terms},
                         {"ad_101@scope_340": Decimal("8.65"), "ad_102@scope_340": Decimal("5.75")})

    def test_case_36_question_contribution_terms(self):
        self.assertEqual({v.candidate_id: (v.value_per_outcome_usd, v.source) for v in ALL["case_36"].value_terms},
                         {"ad_09@scope_1379": (Decimal("22"), "question_terms"),
                          "ad_11@scope_1379": (Decimal("25"), "question_terms")})
        self.assertIn("one_more_block_stated", [r.reason for r in ALL["case_36"].case_results])

    def test_case_382_dual_gate(self):
        v = verdicts("case_382")
        self.assertEqual(v["ad_107@scope_525"][0], Verdict.ELIGIBLE)
        self.assertEqual(v["ad_108@scope_525"][1], ("secondary_below_floor",))
        self.assertEqual(result("case_382", "ad_107@scope_525", "second_metric_gate").reason, "second_metric_zero")

    def test_case_642_worst_case_reaches_exact_limit(self):
        r = result("case_642", "ad_191@scope_1462", "secondary_threshold")
        self.assertEqual(r.reason, "secondary_worst_case_within_limit")
        self.assertIn(("worst_pct", "2"), r.values)

    def test_creative_prerequisites_hold(self):
        for c in ("case_61", "case_639"):
            self.assertTrue(all(v == Verdict.HELD for v, _ in verdicts(c).values()))

    def test_fixed_option_plans_never_eligible(self):
        for c in ("case_293", "case_442"):
            self.assertFalse(any(v == Verdict.ELIGIBLE for v, _ in verdicts(c).values()))


class TestSlotQuotesAreNotCreativeHolds(unittest.TestCase):
    """P2.0 / D2 regression: limit rows that quote experiment-slot logistics are not creative conditions."""

    CORRECTED = {"case_50": ("ad_01@scope_287", "ad-limit_10"), "case_88": ("ad_01@scope_289", "ad-limit_13"),
                 "case_433": ("ad_24@scope_253", "ad-limit_698"), "case_459": ("ad_24@scope_1306", "ad-limit_701")}

    def test_four_candidates_no_longer_held_and_quote_preserved(self):
        for case, (cid, lid) in self.CORRECTED.items():
            d = ALL[case].decision(cid)
            self.assertNotIn("creative_inspection_required", d.reasons, case)
            self.assertEqual(d.verdict, Verdict.ELIGIBLE, case)
            info = result(case, cid, "test_slot_terms")
            self.assertEqual((info.outcome, info.reason, info.source_ids),
                             (Outcome.INFO, "test_slot_terms_recorded", (lid,)))
            self.assertEqual(result(case, cid, "ad_limit").outcome, Outcome.PASS)

    def test_only_these_four_rows_use_the_family(self):
        from campaign_agent.allocation.rules import classify_limit_reason
        fams = collections.Counter(classify_limit_reason(l.reason)[0]
                                   for ls in DS.limits_by_scope.values() for l in ls)
        self.assertEqual(fams["test_slot_terms"], 4)
        self.assertEqual(fams["creative_requirement"], 87)

    def test_genuine_creative_holds_untouched(self):
        for case, cid in (("case_71", "ad_200@scope_1094"), ("case_639", "ad_71@scope_1455"),
                          ("case_52", "ad_71@scope_191")):
            self.assertIn("creative_inspection_required", ALL[case].decision(cid).reasons, case)


class WholeDataset(unittest.TestCase):
    def test_every_non_eligible_candidate_has_reason_and_every_result_is_structured(self):
        for cc in ALL.values():
            for d in cc.decisions:
                if d.verdict is not Verdict.ELIGIBLE:
                    self.assertTrue(d.primary_reason, d.candidate_id)
                for r in d.results:
                    self.assertIsInstance(r.outcome, Outcome)
                    self.assertTrue(r.reason)

    def test_experiment_grades_never_change_verdicts(self):
        for cc in ALL.values():
            for d in cc.decisions:
                for r in d.results:
                    if r.constraint == "experiment_evidence":
                        self.assertEqual(r.outcome, Outcome.INFO)

    def test_no_worked_sample_allocation_funds_a_rejected_or_held_candidate(self):
        path = os.path.join(DEFAULT_DATASET_DIR, "sample_output.csv")
        funded = 0
        with open(path, encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                v = verdicts(row["case_id"])
                for a in json.loads(row["allocations_json"]):
                    if a["allocation_usd"] > 0:
                        funded += 1
                        cid = f"{a['ad_variant_id']}@{a['scope']['scope_id']}"
                        self.assertEqual(v[cid][0], Verdict.ELIGIBLE, (row["case_id"], cid, v.get(cid)))
        self.assertEqual(funded, 59)

    def test_coverage_counts(self):
        cnt = collections.Counter(d.verdict for cc in ALL.values() for d in cc.decisions)
        self.assertEqual(sum(cnt.values()), 1377)
        # P2.0 / D2: 4 false creative holds (test-slot quotes) corrected: was (898, 348, 131)
        self.assertEqual((cnt[Verdict.ELIGIBLE], cnt[Verdict.REJECTED], cnt[Verdict.HELD]), (902, 348, 127))

    def test_deterministic_rerun(self):
        for c in ("case_17", "case_55", "case_642", "case_293"):
            again = evaluate(DS, build_case_evidence(DS, c))
            self.assertEqual(again.digest(), ALL[c].digest())


if __name__ == "__main__":
    unittest.main()
