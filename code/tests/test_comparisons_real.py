"""P2.2 A/B comparisons against the real (read-only) kickoff dataset."""
import collections
import os
import sys
import unittest
from decimal import Decimal
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from campaign_agent.allocation.constraints import evaluate  # noqa: E402
from campaign_agent.dataset import Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402
from campaign_agent.report import (build_case_comparisons, build_case_metrics, comparisons_digest,  # noqa: E402
                                   validate_case_comparisons)
from campaign_agent.report.comparisons import BANNED_CAUSAL  # noqa: E402

DS = CC = CM = CS = None


def setUpModule():
    global DS, CC, CM, CS
    DS = Dataset.from_dir()
    ev = {c: build_case_evidence(DS, c) for c in DS.requests}
    CC = {c: evaluate(DS, ev[c]) for c in DS.requests}
    CM = {c: build_case_metrics(ev[c], CC[c]) for c in DS.requests}
    CS = {c: build_case_comparisons(ev[c], CC[c], CM[c]) for c in DS.requests}


def analyses(scored_only=False):
    for c, cs in CS.items():
        if scored_only and DS.requests[c].is_sample:
            continue
        yield from cs.analyses


class Coverage(unittest.TestCase):
    def test_counts_and_grades(self):
        self.assertEqual(len(CS), 537)
        self.assertEqual(sum(1 for cs in CS.values() if cs.analyses), 98)
        self.assertEqual(sum(cs.hidden_after_cutoff for cs in CS.values()), 0)
        self.assertEqual(collections.Counter(x.grade for x in analyses()),
                         dict(reliable=35, confounded=27, treatment_unverified=20, incomplete=12, contaminated=4))
        self.assertEqual(collections.Counter(x.grade for x in analyses(True)),
                         dict(reliable=34, confounded=26, treatment_unverified=20, incomplete=12, contaminated=4))

    def test_grade_equals_p12(self):
        for c, cs in CS.items():
            p12 = {e.comparison_id: e for e in CC[c].experiments}
            for x in cs.analyses:
                self.assertEqual((x.grade, tuple(x.grade_reasons)),
                                 (p12[x.comparison_id].causal_status, tuple(p12[x.comparison_id].reasons)), c)

    def test_every_case_validates_independently(self):
        n = 0
        for c, cs in CS.items():
            rep = validate_case_comparisons(DS, CC[c], cs)
            self.assertTrue(rep.ok, (c, rep.errors[:5]))
            n += rep.checks
        self.assertGreater(n, 8000)

    def test_orientation(self):
        o = collections.Counter(x.orientation for x in analyses())
        self.assertEqual(o, {"control_to_treatment": 68, "arm_01_to_arm_02": 30})
        for x in analyses():
            if x.orientation == "arm_01_to_arm_02":
                self.assertEqual({a.role for a in x.arms}, {"unlabelled"})
                self.assertEqual(x.reference_arm, "arm_01")


class Content(unittest.TestCase):
    def test_mapped_arms_equal_p21_candidate_metrics(self):
        n = 0
        for c, cs in CS.items():
            ent = {e.candidate_id: e for e in CM[c].entries}
            for x in cs.analyses:
                for a in x.arms:
                    if a.candidate_id and a.combined:
                        e = ent[a.candidate_id]
                        self.assertEqual(a.qualifying_outcomes.exact, e.qualifying_outcomes.exact, c)
                        self.assertEqual(a.cost_per_outcome.exact, e.metric("cost_per_outcome").exact, c)
                        self.assertEqual(a.primary.exact, e.primary.exact, c)
                        self.assertEqual(a.spend.exact, e.spend.exact, c)
                        n += 1
        self.assertGreater(n, 180)

    def test_pooling_only_when_verified(self):
        for x in analyses():
            for a in x.arms:
                if len(a.delivery_ids) > 1:
                    self.assertEqual(a.combined, a.combine_reason == "pooling_verified", x.case_id)

    def test_contaminated_reported_per_delivery_without_credit(self):
        for x in analyses():
            if x.grade == "contaminated":
                self.assertEqual(x.claim_level, "raw_numbers_only")
                self.assertTrue(x.finding.startswith("Raw results, labelled contaminated"), x.case_id)

    def test_claim_restrictions(self):
        for x in analyses():
            if x.claim_level != "single_element_credit":
                self.assertIsNone(BANNED_CAUSAL.search(x.finding), (x.case_id, x.finding))
            if x.grade == "reliable":
                self.assertEqual(len(x.varied), 1, x.case_id)
            if x.grade == "confounded":
                self.assertGreaterEqual(len(x.varied), 2, x.case_id)
            if x.grade == "treatment_unverified":
                self.assertEqual(len(x.catalog), 2, x.case_id)
            self.assertEqual(x.unparsed_change_text, (), x.case_id)

    def test_case_01_and_case_32(self):
        x = CS["case_01"].analyses[0]
        self.assertEqual((x.grade, x.varied), ("reliable", ("attachment (video versus text only)",)))
        c, t = x.arm("arm_01"), x.arm("arm_02")
        self.assertEqual((c.role, c.cost_per_outcome.exact, c.secondary_rate.exact), ("control", 6, 12))
        self.assertEqual((t.role, t.cost_per_outcome.exact, t.secondary_rate.exact), ("treatment", 9, 4))
        self.assertIn("12% (3/25), which missed the 10% limit", x.finding)
        self.assertIn("4% (1/25), which met the 10% limit", x.finding)
        self.assertEqual(x.held_fixed, ("copy", "CTA", "offer", "audience", "placement", "delivery dates", "spend"))
        y = CS["case_32"].analyses[0]
        self.assertEqual((y.grade, y.varied, y.held_fixed), ("confounded", ("cup composition", "featured flavor"),
                                                             ("audience", "placement", "caption", "spend")))
        self.assertEqual([(a.spend.exact, a.qualifying_outcomes.exact) for a in y.arms],
                         [(Fraction(36), 18), (Fraction(36), 12)])
        self.assertEqual(y.difference("outcome_lift_pct").reported, Decimal("-33.33"))

    def test_deterministic(self):
        for c in ("case_01", "case_32", "case_58"):
            ev = build_case_evidence(DS, c)
            again = build_case_comparisons(ev, CC[c], build_case_metrics(ev, CC[c]))
            self.assertEqual(comparisons_digest(again), comparisons_digest(CS[c]))



class Revision(unittest.TestCase):
    def test_case_32_lift_and_advantage(self):
        y = CS["case_32"].analyses[0]
        self.assertEqual(y.difference("outcome_lift_pct").reported, Decimal("-33.33"))        # treatment vs control
        adv = y.difference("leading_arm_outcome_advantage_pct")
        self.assertEqual((adv.reported, y.leading_arm), (Decimal("50.00"), "arm_01"))         # the oolong control
        self.assertIn("The control (arm_01) had 50% more qualifying outcomes than the treatment (arm_02), as tested "
                      "(18 versus 12).", y.finding)
        self.assertIn("the observed lift is -33.33%", y.finding)

    def test_case_58_settled_parts_per_delivery(self):
        x = CS["case_58"].analyses[0]
        self.assertEqual((x.grade, x.claim_level), ("incomplete", "settled_parts_only"))
        self.assertEqual(x.differences, ())
        for t in ("delivery_698 spent $369.55 with qualifying outcomes pending until 2026-09-01, after the decision "
                  "deadline", "8.45% (30/355), which met the 10% limit", "delivery_699 spent $246.35",
                  "9.3% (20/215), which met the 10% limit", "pooling of its deliveries is not verified",
                  "The control (arm_01) spent $615.90 for 55 qualifying outcomes ($11.20 each)"):
            self.assertIn(t, x.finding)
        self.assertEqual(x.held_fixed, ("offer", "CTA", "media", "original body copy", "market", "channel",
                                        "delivery dates", "mutually exclusive assignment roster",
                                        "matched audit window"))

    def test_catalog_differences_replace_generic_presentation(self):
        n = 0
        for x in analyses():
            self.assertNotIn("presentation (not verified)", x.varied, x.case_id)
            if x.catalog:
                n += 1
        self.assertEqual(n, 30)
        y = CS["case_71"].analyses[0]
        self.assertEqual((y.grade, y.varied), ("treatment_unverified",
                                               ("played window (0.4 s to 4.4 s versus 31.7 s to 35.8 s)",)))
        z = CS["case_249"].analyses[0]
        self.assertEqual((z.grade, z.varied), ("confounded", ("CTA label (Learn More versus Install Now)",
                                                              "played window (0 s to 3.9 s versus 0 s to 10.005 s)")))

    def test_money_contract_and_held_fixed(self):
        import json
        import re
        from campaign_agent.report import comparison_contract_entry
        for x in analyses():
            for m in re.findall(r"\$[\d.]+", x.finding):
                self.assertRegex(m, r"^\$\d+\.\d\d$", x.case_id)
            for h in x.held_fixed:
                self.assertNotIn(" and ", h, x.case_id)
            e = comparison_contract_entry(x)
            back = json.loads(json.dumps(e), parse_float=Decimal)
            self.assertEqual(back["causal_status"]["grade"], x.grade)
            self.assertEqual([a["spend_usd"] for a in back["arm_results"]], [a.spend.reported for a in x.arms])


if __name__ == "__main__":
    unittest.main()
