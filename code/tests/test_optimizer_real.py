"""P1.3 optimizer against the real (read-only) kickoff dataset.

Every case is optimized and independently verified. All 37 worked samples are
compared allocation-by-allocation and on unallocated budget. Discrete-case pins
come from the case-intelligence hand calculations (R10/R11), not from labels.
"""
import collections
import csv
import json
import os
import sys
import unittest
from decimal import Decimal
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from campaign_agent.allocation.constraints import Verdict, evaluate  # noqa: E402
from campaign_agent.allocation.optimizer import SolveStatus, optimize  # noqa: E402
from campaign_agent.allocation.verify import verify  # noqa: E402
from campaign_agent.dataset import DEFAULT_DATASET_DIR, Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402

DS = CC = RES = None


def setUpModule():
    global DS, CC, RES
    DS = Dataset.from_dir()
    CC = {c: evaluate(DS, build_case_evidence(DS, c)) for c in DS.requests}
    RES = {c: optimize(cc) for c, cc in CC.items()}


def amounts(c):
    return {a.candidate_id: a.amount_usd for a in RES[c].allocations}


class AllCases(unittest.TestCase):
    def test_every_case_optimal_and_independently_verified(self):
        self.assertEqual(len(RES), 537)
        for c, r in RES.items():
            self.assertIs(r.status, SolveStatus.OPTIMAL, c)
            rep = verify(CC[c], r)
            self.assertTrue(rep.ok, (c, rep.errors))
            self.assertEqual(rep.independent_optimum, r.objective_value, c)

    def test_held_and_rejected_never_funded_and_reasons_preserved(self):
        for c, r in RES.items():
            verdict = {d.candidate_id: d for d in CC[c].decisions}
            for e in r.ledger:
                d = verdict[e.candidate_id]
                if d.verdict is not Verdict.ELIGIBLE:
                    self.assertEqual(r.allocation(e.candidate_id), 0)
                    self.assertEqual(e.reasons, d.reasons)

    def test_unallocated_explained(self):
        for c, r in RES.items():
            if r.unallocated_usd > 0:
                self.assertTrue(r.unallocated_reasons, c)
                self.assertNotIn("unexplained", r.unallocated_reasons, c)

    def test_open_ambiguities_carried_forward(self):
        self.assertTrue(RES["case_642"].open_ambiguities)
        self.assertTrue(any("one_more_block" in a for a in RES["case_36"].open_ambiguities))

    def test_deterministic_digests(self):
        for c in ("case_17", "case_54", "case_82", "case_470"):
            again = optimize(evaluate(DS, build_case_evidence(DS, c)))
            self.assertEqual(again.digest(), RES[c].digest())


class WorkedSamples(unittest.TestCase):
    def test_all_37_samples_match_reference_allocations_exactly(self):
        path = os.path.join(DEFAULT_DATASET_DIR, "sample_output.csv")
        n = 0
        with open(path, encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                n += 1
                c = row["case_id"]
                ref = {f"{a['ad_variant_id']}@{a['scope']['scope_id']}": Decimal(str(a["allocation_usd"]))
                       for a in json.loads(row["allocations_json"]) if a["allocation_usd"]}
                self.assertEqual(amounts(c), ref, c)
                self.assertEqual(RES[c].unallocated_usd, Decimal(row["unallocated_budget_usd"]), c)
        self.assertEqual(n, 37)


class RealStructures(unittest.TestCase):
    def test_case_54_one_complete_block(self):
        self.assertEqual(amounts("case_54"), {"ad_41@scope_336": Decimal("150")})
        self.assertEqual(RES["case_54"].allocations[0].projected_outcomes, 11)
        self.assertEqual(RES["case_54"].unallocated_usd, Decimal("10"))

    def test_case_59_alternative_net_after_incentive(self):
        self.assertEqual(amounts("case_59"), {"ad_101@scope_340": Decimal("135")})
        self.assertEqual(RES["case_59"].objective_value, Fraction("46.65"))

    def test_case_470_no_positive_alternative_leaves_budget(self):
        self.assertEqual((amounts("case_470"), RES["case_470"].unallocated_usd), ({}, Decimal("135")))

    def test_case_82_shared_cap(self):
        self.assertEqual(amounts("case_82"), {"ad_135@scope_1381": Decimal("72"), "ad_136@scope_1382": Decimal("38")})
        self.assertEqual(RES["case_82"].unallocated_usd, Decimal("15"))

    def test_case_62_blocked_room_not_transferred(self):
        self.assertEqual(amounts("case_62"), {"ad_136@scope_675": Decimal("62")})

    def test_case_55_zero_outcome_ad_unfunded(self):
        self.assertEqual(amounts("case_55"), {"ad_47@scope_338": Decimal("60")})

    def test_corrected_false_holds_now_funded(self):
        # P2.0 / D2: test-slot quotes no longer hold the rollout ad
        self.assertEqual(amounts("case_433"), {"ad_24@scope_253": Decimal("110")})
        self.assertEqual(RES["case_433"].unallocated_usd, Decimal("30"))
        self.assertEqual(amounts("case_50"), {"ad_01@scope_287": Decimal("47"), "ad_05@scope_288": Decimal("68")})

    def test_no_partial_blocks_anywhere(self):
        for c, cc in CC.items():
            for st in cc.structures:
                for o in st.options:
                    self.assertIn(RES[c].allocation(o.candidate_id), (Decimal(0), o.price_usd), c)
