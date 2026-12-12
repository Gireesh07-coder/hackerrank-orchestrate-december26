"""P1.3 optimizer and independent verifier: synthetic, adversarial and oracle tests (no real data)."""
import dataclasses
import itertools
import math
import os
import random
import sys
import unittest
from decimal import Decimal
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from campaign_agent.allocation.constraints import Cap  # noqa: E402
from campaign_agent.allocation.lp import maximize  # noqa: E402
from campaign_agent.allocation.optimizer import SolveStatus, is_laminar, optimize  # noqa: E402
from campaign_agent.allocation.verify import verify  # noqa: E402
from tests.test_constraints import CFx  # noqa: E402

BLOCK = "Signed indivisible booking for the next flight: ${} total."
TERMS = "Signed account finance terms for this full ${} booking. Contribution is ${} per qualifying order."
BLOCK_Q = ("Book at most one complete block at its signed amount. No partial blocks. For each block, divide its "
           "quoted budget by the historical spend on that ad and multiply by the qualifying outcomes from that same "
           "delivery. Round the projected count down to a whole outcome.")
ALT_Q = ("The reservations are full-budget alternatives. Use at most one and leave the budget unallocated if neither "
         "offers positive net value. For each, project whole qualifying outcomes by multiplying its reservation "
         "price by historical outcomes per historical ad dollar and rounding down.")


def solve(f):
    cc = f.run()
    res = optimize(cc)
    rep = verify(cc, res)
    return cc, res, rep


def amounts(res):
    return {a.candidate_id: a.amount_usd for a in res.allocations}


def ledger(res):
    return {e.candidate_id: e for e in res.ledger}


class Continuous(unittest.TestCase):
    def test_competing_candidates_best_rate_first_then_remainder(self):
        f = CFx(budget="100").scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1", spend=100.0, outcomes=10).limit("l1", "scope_1", "ad_1", 60)
        f.ad("ad_2").good("ad_2", "scope_1", spend=100.0, outcomes=20).limit("l2", "scope_1", "ad_2", 70)
        _, res, rep = solve(f)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(amounts(res), {"ad_1@scope_1": Decimal("30"), "ad_2@scope_1": Decimal("70")})
        self.assertEqual(res.objective_value, Fraction(17))      # 70*0.2 + 30*0.1
        self.assertEqual(res.unallocated_usd, Decimal("0"))

    def test_shared_cap_with_individual_caps_leaves_exact_remainder(self):
        q = "The shared cap covers ad_1 and ad_2 together. The shared cap published and effective on 2026-06-01 is $110."
        f = CFx(budget="125").q(q).scope("scope_1").scope("scope_2")
        f.ad("ad_1").good("ad_1", "scope_1", outcomes=9).limit("l1", "scope_1", "ad_1", 72)
        f.ad("ad_2").good("ad_2", "scope_2", outcomes=5).limit("l2", "scope_2", "ad_2", 53)
        _, res, rep = solve(f)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(amounts(res), {"ad_1@scope_1": Decimal("72"), "ad_2@scope_2": Decimal("38")})
        self.assertEqual(res.unallocated_usd, Decimal("15"))
        self.assertIn("shared_cap_1", [c for a in res.allocations for c in a.binding_caps])

    def test_scope_cap_binds_two_ads_in_same_scope(self):
        f = CFx(budget="200").scope("scope_1", cap=50).scope("scope_2")
        f.ad("ad_1").good("ad_1", "scope_1", outcomes=9).good("ad_1", "scope_2", outcomes=1)
        f.ad("ad_2").good("ad_2", "scope_1", outcomes=8)
        _, res, rep = solve(f)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(amounts(res), {"ad_1@scope_1": Decimal("50"), "ad_1@scope_2": Decimal("150")})
        self.assertEqual(ledger(res)["ad_2@scope_1"].status, "no_room")

    def test_held_and_rejected_never_funded_even_when_best(self):
        f = CFx(budget="100").scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1", outcomes=50).limit("l1", "scope_1", "ad_1", 80,
                                                                reason="Do not ship the motion cut.")
        f.ad("ad_2").good("ad_2", "scope_1", outcomes=40, num=9, den=50)
        f.ad("ad_3").good("ad_3", "scope_1", outcomes=1)
        _, res, rep = solve(f)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(amounts(res), {"ad_3@scope_1": Decimal("100")})
        led = ledger(res)
        self.assertEqual((led["ad_1@scope_1"].status, led["ad_1@scope_1"].reasons),
                         ("held", ("creative_inspection_required",)))
        self.assertEqual(led["ad_2@scope_1"].status, "rejected")
        self.assertTrue(any(r.startswith("unfundable_candidates") for r in res.unallocated_reasons) or
                        res.unallocated_usd == 0)

    def test_nothing_fundable_leaves_full_budget_with_reason(self):
        f = CFx(budget="90").scope("scope_1", cap=0).ad("ad_1").good("ad_1", "scope_1")
        _, res, rep = solve(f)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual((res.allocations, res.unallocated_usd), ((), Decimal("90")))
        self.assertTrue(res.unallocated_reasons[0].startswith("no_fundable_candidate"))

    def test_ties_broken_by_candidate_order_and_recorded(self):
        f = CFx(budget="50").scope("scope_1")
        f.ad("ad_2").good("ad_2", "scope_1", outcomes=5).ad("ad_1").good("ad_1", "scope_1", outcomes=5)
        _, res, rep = solve(f)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(len(res.allocations), 1)
        self.assertEqual(res.allocations[0].candidate_id, "ad_1@scope_1")   # natural order, not insertion order
        self.assertTrue(res.ties)
        self.assertEqual(solve(f)[1].digest(), res.digest())


class Objectives(unittest.TestCase):
    TERMS_Q = ("The signed contribution terms published and effective on 2026-06-01 are $3 per qualifying unit for "
               "ad_1 and $30 for ad_2.")

    def _two(self, objective):
        f = CFx(budget="100").q(self.TERMS_Q).set(objective=objective).scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1", outcomes=20)      # 2 per $10 → most outcomes
        f.ad("ad_2").good("ad_2", "scope_1", outcomes=5)       # 0.5 per $10 but worth $30 each
        return solve(f)

    def test_cost_per_outcome_and_net_value_pick_different_winners(self):
        _, a, ra = self._two("cost_per_outcome")
        _, b, rb = self._two("net_value")
        self.assertTrue(ra.ok and rb.ok, (ra.errors, rb.errors))
        self.assertEqual(list(amounts(a)), ["ad_1@scope_1"])
        self.assertEqual(list(amounts(b)), ["ad_2@scope_1"])
        self.assertEqual(b.objective_value, Fraction(100) * (Fraction(5, 10) * 30 - 1))
        self.assertEqual(a.objective_unit, "expected_qualifying_outcomes")
        self.assertEqual(b.objective_unit, "net_value_usd")

    def test_max_confirmed_outcomes_maximizes_outcomes(self):
        _, res, rep = self._two("max_confirmed_outcomes")
        self.assertTrue(rep.ok)
        self.assertEqual(res.objective_value, Fraction(200))

    def test_zero_and_negative_net_value_not_funded_fewer_is_better(self):
        f = CFx(budget="100").set(objective="net_value", outcome_value_usd="2").scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1", spend=10.0, outcomes=5)    # 0.5*2-1 = 0
        f.ad("ad_2").good("ad_2", "scope_1", spend=10.0, outcomes=4)    # negative
        f.ad("ad_3").good("ad_3", "scope_1", spend=10.0, outcomes=10).limit("l3", "scope_1", "ad_3", 30)
        _, res, rep = solve(f)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(amounts(res), {"ad_3@scope_1": Decimal("30")})
        self.assertEqual(res.unallocated_usd, Decimal("70"))
        led = ledger(res)
        self.assertEqual(led["ad_1@scope_1"].status, "nonpositive_value")
        self.assertEqual(led["ad_2@scope_1"].status, "nonpositive_value")
        self.assertIn("nonpositive_value", res.unallocated_reasons)

    def test_net_value_without_terms_is_held_not_valued_at_zero(self):
        f = CFx(budget="100").set(objective="net_value").scope("scope_1").ad("ad_1").good("ad_1", "scope_1")
        _, res, rep = solve(f)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(ledger(res)["ad_1@scope_1"].status, "held")
        self.assertEqual(res.unallocated_usd, Decimal("100"))


class Discrete(unittest.TestCase):
    def _blocks(self, budget="160", q=BLOCK_Q, prices=(150, 71), outcomes=(108, 156)):
        f = CFx(budget=budget).q(q).set(objective="max_confirmed_outcomes").scope("scope_1")
        for i, (p, o) in enumerate(zip(prices, outcomes), 1):
            f.ad(f"ad_{i}").good(f"ad_{i}", "scope_1", spend=1453.08, outcomes=o) \
                .limit(f"l{i}", "scope_1", f"ad_{i}", p, reason=BLOCK.format(p))
        return solve(f)

    def test_block_choice_beats_greedy_by_rate(self):
        cc, res, rep = self._blocks()
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(amounts(res), {"ad_1@scope_1": Decimal("150")})
        self.assertEqual(res.allocations[0].projected_outcomes, 11)
        self.assertEqual(res.unallocated_usd, Decimal("10"))
        self.assertIn("discrete_remainder", res.unallocated_reasons)
        # naive greedy by rate takes the better-rate block first and cannot fit the other: fewer outcomes
        greedy = math.floor(Fraction(71 * 156) / Fraction(Decimal("1453.08")))
        self.assertLess(greedy, res.objective_value)

    def test_at_most_one_block_even_if_both_fit(self):
        cc, res, rep = self._blocks(budget="300")
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(len(res.allocations), 1)
        self.assertEqual(res.unallocated_usd, Decimal("150"))

    def test_block_projecting_zero_is_not_bought(self):
        cc, res, rep = self._blocks(budget="100", prices=(5, 6), outcomes=(108, 156))
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(res.allocations, ())          # floor(5*108/1453.08)=0: spending gains nothing
        self.assertIn("no_option_improves_objective", res.unallocated_reasons)

    def test_block_too_expensive_for_budget(self):
        cc, res, rep = self._blocks(budget="100")
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(amounts(res), {"ad_2@scope_1": Decimal("71")})

    def _alts(self, contrib=("9.20", "6.30"), incentive="0.55"):
        f = CFx(budget="135").q(ALT_Q).set(objective="net_value", incentive_cost_usd=incentive).scope("scope_1")
        for i, (cv, o) in enumerate(zip(contrib, (144, 108)), 1):
            f.ad(f"ad_{i}").good(f"ad_{i}", "scope_1", spend=988.47, outcomes=o) \
                .limit(f"l{i}", "scope_1", f"ad_{i}", 135, reason=TERMS.format(135, cv))
        return solve(f)

    def test_alternatives_pick_highest_positive_net(self):
        cc, res, rep = self._alts()
        self.assertTrue(rep.ok, rep.errors)
        # floor(135*144/988.47)=19 → 19*(9.20-0.55)-135 = 29.35 ; floor(135*108/988.47)=14 → 14*5.75-135 < 0
        self.assertEqual(amounts(res), {"ad_1@scope_1": Decimal("135")})
        self.assertEqual(res.objective_value, Fraction("29.35"))

    def test_alternatives_all_negative_leave_budget(self):
        cc, res, rep = self._alts(contrib=("5.25", "6.50"))
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual((res.allocations, res.unallocated_usd), ((), Decimal("135")))
        self.assertTrue(all(e.reasons == ("nonpositive_value",) for e in res.ledger))

    def test_block_plus_continuous_candidate_share_budget(self):
        f = CFx(budget="200").q(BLOCK_Q).set(objective="max_confirmed_outcomes").scope("scope_1").scope("scope_2")
        f.ad("ad_1").good("ad_1", "scope_1", spend=100.0, outcomes=10) \
            .limit("l1", "scope_1", "ad_1", 150, reason=BLOCK.format(150))
        f.ad("ad_2").good("ad_2", "scope_2", spend=100.0, outcomes=12)
        cc, res, rep = solve(f)
        self.assertTrue(rep.ok, rep.errors)
        # continuous ad_2 alone: 200*0.12 = 24 ; block 15 + 50*0.12 = 21 → buying the block is worse
        self.assertEqual(amounts(res), {"ad_2@scope_2": Decimal("200")})
        self.assertEqual(ledger(res)["ad_1@scope_1"].status, "option_not_selected")


class NonLaminar(unittest.TestCase):
    def test_overlapping_caps_use_exact_lp_where_greedy_fails(self):
        f = CFx(budget="100").scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1", spend=10.0, outcomes=3)
        f.ad("ad_2").good("ad_2", "scope_1", spend=10.0, outcomes=2)
        f.ad("ad_3").good("ad_3", "scope_1", spend=10.0, outcomes=2)
        cc = f.run()
        extra = (Cap("x12", "shared", ("ad_1@scope_1", "ad_2@scope_1"), Decimal("10"), ()),
                 Cap("x13", "shared", ("ad_1@scope_1", "ad_3@scope_1"), Decimal("10"), ()))
        cc = dataclasses.replace(cc, caps=cc.caps + extra)
        self.assertFalse(is_laminar([frozenset(c.members) for c in cc.caps]))
        res = optimize(cc)
        rep = verify(cc, res)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual((res.status, res.proof), (SolveStatus.OPTIMAL, "enumerated_options+exact_lp"))
        self.assertEqual(amounts(res), {"ad_2@scope_1": Decimal("10"), "ad_3@scope_1": Decimal("10")})
        self.assertEqual(res.objective_value, Fraction(4))   # greedy would take ad_1=10 → 3

    def test_lp_solver_exact(self):
        r = maximize([3, 2, 2], [[1, 1, 0], [1, 0, 1], [1, 1, 1]], [10, 10, 100])
        self.assertEqual(r.value, Fraction(40))
        r = maximize([1, 1], [[2, 1], [1, 2]], [1, 1])
        self.assertEqual((r.value, r.x), (Fraction(2, 3), (Fraction(1, 3), Fraction(1, 3))))


class BruteForceOracle(unittest.TestCase):
    """Compare against exhaustive whole-dollar enumeration on small random laminar instances."""

    def test_random_instances_match_oracle(self):
        rng = random.Random(20261212)
        for trial in range(40):
            budget = rng.randint(5, 25)
            f = CFx(budget=str(budget))
            n_scopes = rng.randint(1, 2)
            caps = {}
            for s in range(1, n_scopes + 1):
                cap = rng.choice([None, rng.randint(0, 20)])
                caps[f"scope_{s}"] = cap
                f.scope(f"scope_{s}", cap=cap)
            items = []
            for i in range(1, rng.randint(2, 3) + 1):
                sid = f"scope_{rng.randint(1, n_scopes)}"
                spend, outs = rng.choice([10.0, 20.0, 30.0]), rng.randint(1, 9)
                lim = rng.choice([None, rng.randint(0, 15)])
                f.ad(f"ad_{i}").good(f"ad_{i}", sid, spend=spend, outcomes=outs)
                if lim is not None:
                    f.limit(f"l{i}", sid, f"ad_{i}", lim)
                items.append((f"ad_{i}@{sid}", sid, Fraction(outs) / Fraction(Decimal(str(spend))), lim))
            cc, res, rep = solve(f)
            self.assertTrue(rep.ok, (trial, rep.errors))
            best = Fraction(0)
            ranges = [range(0, budget + 1) for _ in items]
            for xs in itertools.product(*ranges):
                if sum(xs) > budget:
                    continue
                ok = True
                for (cid, sid, _, lim), x in zip(items, xs):
                    if lim is not None and x > lim:
                        ok = False
                    if caps[sid] is not None and caps[sid] == 0 and x > 0:
                        ok = False
                for sid, cap in caps.items():
                    if cap is not None and sum(x for (cid, s, _, _), x in zip(items, xs) if s == sid) > cap:
                        ok = False
                if ok:
                    best = max(best, sum((w * x for (_, _, w, _), x in zip(items, xs)), Fraction(0)))
            self.assertEqual(res.objective_value, best, trial)


class VerifierCatchesTampering(unittest.TestCase):
    def setUp(self):
        f = CFx(budget="100").scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1", outcomes=9).limit("l1", "scope_1", "ad_1", 60)
        f.ad("ad_2").good("ad_2", "scope_1", outcomes=5)
        f.ad("ad_3").good("ad_3", "scope_1", outcomes=50, num=9, den=50)
        self.cc = f.run()
        self.res = optimize(self.cc)
        self.assertTrue(verify(self.cc, self.res).ok)

    def _bad(self, **kw):
        return verify(self.cc, dataclasses.replace(self.res, **kw)).errors

    def test_over_budget_and_wrong_unallocated(self):
        a = self.res.allocations[0]
        big = dataclasses.replace(a, amount_usd=Decimal("90"))
        errs = self._bad(allocations=(big,) + self.res.allocations[1:])
        self.assertTrue(any(e.startswith("cap_exceeded") for e in errs))
        self.assertTrue(any(e.startswith("over_budget") for e in errs))
        self.assertTrue(self._bad(unallocated_usd=Decimal("1")))

    def test_funding_rejected_candidate_detected(self):
        a = dataclasses.replace(self.res.allocations[0], candidate_id="ad_3@scope_1")
        errs = self._bad(allocations=(a,) + self.res.allocations[1:])
        self.assertTrue(any(e.startswith("funded_non_eligible") for e in errs))

    def test_duplicate_and_objective_mismatch_detected(self):
        a = self.res.allocations[0]
        self.assertTrue(any(e.startswith("duplicate") for e in self._bad(allocations=self.res.allocations + (a,))))
        self.assertTrue(any(e.startswith("objective_mismatch")
                            for e in self._bad(objective_value=self.res.objective_value + 1)))

    def test_suboptimal_result_claimed_optimal_detected(self):
        swapped = (dataclasses.replace(self.res.allocations[0], candidate_id="ad_2@scope_1"),)
        led = tuple(dataclasses.replace(e, status="funded" if e.candidate_id == "ad_2@scope_1" else
                                        ("no_room" if e.status == "funded" else e.status), reasons=e.reasons or ("x",))
                    for e in self.res.ledger)
        w = Fraction(5, 10)
        errs = self._bad(allocations=swapped, ledger=led, objective_value=w * Fraction(swapped[0].amount_usd),
                         allocated_usd=swapped[0].amount_usd, unallocated_usd=Decimal(100) - swapped[0].amount_usd)
        self.assertTrue(any(e.startswith("claimed_optimal_but_below_optimum") for e in errs), errs)


if __name__ == "__main__":
    unittest.main()
