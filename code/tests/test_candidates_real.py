"""P1.1 candidate generation against the real (read-only) kickoff dataset.

Expected values were read from the dataset and cross-checked with the worked
sample (case_01), the research report (case_638 pooled arm) and the rule
investigation; they are regression pins, not hand-made labels.
"""
import collections
import json
import os
import subprocess
import sys
import unittest
from decimal import Decimal
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
sys.path.insert(0, CODE)

from campaign_agent.allocation.candidates import ValueState, build_candidates  # noqa: E402
from campaign_agent.dataset import Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402

DS = SETS = None


def setUpModule():
    global DS, SETS
    DS = Dataset.from_dir()
    SETS = {c: build_candidates(build_case_evidence(DS, c)) for c in DS.requests}


def cand(case_id, cid):
    return SETS[case_id].by_id()[cid]


class WholeDataset(unittest.TestCase):
    def test_counts(self):
        cands = [c for s in SETS.values() for c in s.candidates]
        self.assertEqual(len(cands), 1377)
        self.assertEqual(sum(len(s.candidates) for c, s in SETS.items() if not DS.requests[c].is_sample), 1107)
        self.assertEqual(collections.Counter(e.reason for s in SETS.values() for e in s.excluded),
                         {"scope_ineligible": 723})
        scored_max = max(len(s.candidates) for c, s in SETS.items() if not DS.requests[c].is_sample)
        self.assertEqual(scored_max, 4)

    def test_state_counts_match_p0(self):
        cands = [c for s in SETS.values() for c in s.candidates]
        self.assertEqual(collections.Counter(c.outcome.state for c in cands),
                         {ValueState.MEASURED: 1336, ValueState.MEASURED_ZERO: 10, ValueState.PENDING: 31})
        self.assertEqual(collections.Counter(c.secondary.state for c in cands),
                         {ValueState.MEASURED: 1276, ValueState.MEASURED_ZERO: 25, ValueState.PENDING: 76})

    def test_every_candidate_is_eligible_campaign_ad_and_unique(self):
        for case_id, s in SETS.items():
            ev = build_case_evidence(DS, case_id)
            eligible = {x.scope.scope_id for x in ev.eligible_scopes()}
            camp = {a.ad_id for a in ev.campaign_ads}
            ids = [c.candidate_id for c in s.candidates]
            self.assertEqual(len(ids), len(set(ids)), case_id)
            for c in s.candidates:
                self.assertIn(c.scope_id, eligible, case_id)
                self.assertIn(c.ad_id, camp, case_id)

    def test_no_delivery_counted_twice(self):
        for case_id, s in SETS.items():
            dids = [o.delivery_id for c in s.candidates for o in c.observations]
            dids += [d for e in s.excluded for d in e.delivery_ids]
            self.assertEqual(len(dids), len(set(dids)), case_id)

    def test_aggregates_equal_sum_of_observations(self):
        for s in SETS.values():
            for c in s.candidates:
                self.assertEqual(c.spend_usd, sum((o.spend_usd for o in c.observations), Decimal(0)))
                if c.outcome.state.settled:
                    self.assertEqual(c.outcome.count, sum(o.outcome_count for o in c.observations))
                else:
                    self.assertIsNone(c.outcome.count)
                if c.secondary.state.settled:
                    self.assertEqual(c.secondary.rate_pct,
                                     Fraction(100 * c.secondary.numerator, c.secondary.denominator))

    def test_provenance_visible_at_cutoff(self):
        for case_id, s in SETS.items():
            visible = build_case_evidence(DS, case_id).visible_source_ids()
            for c in s.candidates:
                missing = set(c.source_ids) - visible
                self.assertEqual(missing, set(), f"{case_id} {c.candidate_id}")

    def test_pooling_only_within_one_arm(self):
        pooled = [c for s in SETS.values() for c in s.candidates if c.pooled]
        self.assertEqual(len(pooled), 10)
        for c in pooled:
            self.assertTrue(c.comparable)
            self.assertEqual(len(c.experiment_arms), 1)
            self.assertEqual({o.experiment_arms for o in c.observations}, {c.experiment_arms})
        self.assertEqual(sum(not c.comparable for s in SETS.values() for c in s.candidates), 0)

    def test_digest_identical_across_processes_and_cwd(self):
        cmd = [sys.executable, os.path.join(CODE, "candidates_cli.py"), "--all", "--digest"]
        a = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=CODE).stdout)
        b = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True, cwd="/").stdout)
        self.assertEqual(a, b)
        self.assertEqual(a["cases"], 537)


class RealCases(unittest.TestCase):
    def test_case_01_matches_worked_sample_inputs(self):
        s = SETS["case_01"]
        self.assertEqual([c.candidate_id for c in s.candidates],
                         ["ad_12@scope_29", "ad_13@scope_29", "ad_12@scope_110", "ad_13@scope_110"])
        boston_text = cand("case_01", "ad_12@scope_110")
        self.assertEqual((boston_text.spend_usd, boston_text.outcome.count), (Decimal("72.0"), 8))
        self.assertEqual(boston_text.secondary.rate_pct, Fraction(4))
        self.assertEqual((boston_text.ad_limit.active_limit_id, boston_text.ad_limit.max_spend_usd,
                          boston_text.ad_limit.remaining_capacity), ("ad-limit_01", Decimal(55), 12))
        self.assertEqual(boston_text.scope_cap_usd, Decimal(70))
        self.assertEqual(cand("case_01", "ad_13@scope_110").secondary.rate_pct, Fraction(12))
        seattle_text = cand("case_01", "ad_12@scope_29")
        self.assertEqual((seattle_text.secondary.state, seattle_text.secondary.denominator),
                         (ValueState.PENDING, 28))
        self.assertIn("secondary_settles_after_deadline", seattle_text.flags)

    def test_case_638_pooled_arm(self):
        c = cand("case_638", "ad_188@scope_1453")
        self.assertTrue(c.pooled)
        self.assertEqual((c.spend_usd, c.outcome.count), (Decimal("115.62"), 27))
        self.assertEqual(c.experiment_arms, (("ab-test_638", "arm_02"),))
        self.assertEqual([o.delivery_id for o in c.observations], ["delivery_2469", "delivery_2470"])

    def test_case_58_pooled_arm_pending(self):
        c = cand("case_58", "ad_184@scope_241")
        self.assertEqual((c.outcome.state, c.outcome.count), (ValueState.PENDING, None))
        self.assertEqual(c.outcome.pending_delivery_ids, ("delivery_698", "delivery_699"))

    def test_case_55_measured_zero(self):
        c = cand("case_55", "ad_46@scope_338")
        self.assertEqual((c.outcome.state, c.outcome.count), (ValueState.MEASURED_ZERO, 0))

    def test_case_38_uncapped(self):
        for c in SETS["case_38"].candidates:
            self.assertIsNone(c.scope_cap_usd)
            self.assertIn("uncapped_scope", c.flags)
        self.assertEqual([(e.ad_id, e.scope_id) for e in SETS["case_38"].excluded], [("ad_67", "scope_330")])

    def test_case_62_blocked_with_scheduled_release(self):
        c = cand("case_62", "ad_135@scope_674")
        self.assertTrue(c.ad_limit.blocked)
        self.assertEqual(c.ad_limit.scheduled_limit_ids, ("ad-limit_139",))

    def test_case_43_vs_case_139_twins(self):
        self.assertEqual(cand("case_43", "ad_41@scope_333").outcome.count, 20)
        self.assertEqual(cand("case_139", "ad_41@scope_386").outcome.state, ValueState.PENDING)


if __name__ == "__main__":
    unittest.main()
