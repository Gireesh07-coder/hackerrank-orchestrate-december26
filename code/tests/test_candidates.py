"""P1.1 candidate generation: synthetic and adversarial tests (no real data)."""
import datetime as dt
import os
import sys
import unittest
from decimal import Decimal
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from campaign_agent.allocation.candidates import ValueState, build_candidates  # noqa: E402
from campaign_agent.allocation.numeric import money, percent, round_half_up  # noqa: E402
from campaign_agent.dataset import Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402

AS_OF, DEADLINE = "2026-06-05", "2026-06-07"


class Fx:
    """Tiny builder for one-case Dataset fixtures."""

    def __init__(self, budget="100"):
        self.req = dict(case_id="c1", campaign_id="k1", question="q", as_of=AS_OF, decision_deadline=DEADLINE,
                        budget_usd=budget, objective="cost_per_outcome", success_event="ev",
                        outcome_value_usd="", incentive_cost_usd="", secondary_metric="m",
                        secondary_operator="<=", secondary_limit_pct="10")
        self.rows = {k: [] for k in ("case_scopes", "ads", "delivery_report", "outcome_reports",
                                     "secondary_reports", "ad_limits", "ab_tests", "video_segment_metrics")}
        self.n = 0

    def scope(self, sid, eligible=1, cap=None, case_id="c1"):
        self.rows["case_scopes"].append(dict(scope_id=sid, case_id=case_id, country="US", region="R", audience="a",
                                             platform="p", channel="c", eligible=eligible, max_spend_usd=cap))
        return self

    def ad(self, aid, source="campaign", campaign="k1"):
        self.rows["ads"].append(dict(ad_id=aid, campaign_id=campaign, media_path="", ad_source=source, brand="B"))
        return self

    def delivery(self, did, sid, aid, spend=10.0, date="2026-05-20", clicks=1):
        self.rows["delivery_report"].append(dict(delivery_id=did, scope_id=sid, delivery_date=date, impressions=100,
                                                 clicks=clicks, spend_usd=spend, ad_id=aid))
        return self

    def outcome(self, did, count, rep="2026-05-25", settles=None, event="ev", definition=None):
        self.n += 1
        self.rows["outcome_reports"].append(dict(report_id=f"o{self.n}", delivery_id=did, event=event, stage="outcome",
                                                 count=count, reported_on=rep, settles_on=settles,
                                                 measurement_definition=definition))
        return self

    def secondary(self, did, num, den, rep="2026-05-26", settles=None, window=7, metric="m"):
        self.n += 1
        self.rows["secondary_reports"].append(dict(report_id=f"s{self.n}", delivery_id=did, metric=metric,
                                                   numerator=num, denominator=den, window_days=window,
                                                   reported_on=rep, settles_on=settles))
        return self

    def limit(self, lid, sid, aid, spend, eff="2026-06-01", rep="2026-06-01", capacity=None):
        self.rows["ad_limits"].append(dict(limit_id=lid, scope_id=sid, ad_id=aid, max_spend_usd=spend,
                                           remaining_capacity=capacity, effective_on=eff, reported_on=rep, reason="r"))
        return self

    def arm(self, cid, arm, did, rep="2026-06-01"):
        self.rows["ab_tests"].append(dict(comparison_id=cid, arm_id=arm, delivery_id=did, assignment_method="",
                                          changed_element="", held_fixed="", reported_on=rep))
        return self

    def build(self):
        ds = Dataset.from_rows(self.rows, [self.req])
        self.issues = ds.integrity_issues()
        return build_candidates(build_case_evidence(ds, "c1"))


def one(cs, cid):
    return cs.by_id()[cid]


class GranularityAndAggregation(unittest.TestCase):
    def test_single_delivery_candidate_exact_money(self):
        cs = Fx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1", spend=369.55) \
            .outcome("d1", 12).secondary("d1", 1, 25).build()
        c = one(cs, "ad_1@scope_1")
        self.assertEqual(c.spend_usd, Decimal("369.55"))
        self.assertEqual((c.outcome.state, c.outcome.count), (ValueState.MEASURED, 12))
        self.assertEqual(c.secondary.rate_pct, Fraction(4))
        self.assertFalse(c.pooled)

    def test_same_ad_in_two_scopes_gives_two_candidates(self):
        cs = Fx().scope("scope_1").scope("scope_2").ad("ad_1") \
            .delivery("d1", "scope_1", "ad_1").outcome("d1", 5).secondary("d1", 0, 5) \
            .delivery("d2", "scope_2", "ad_1").outcome("d2", 6).secondary("d2", 1, 6).build()
        self.assertEqual([c.candidate_id for c in cs.candidates], ["ad_1@scope_1", "ad_1@scope_2"])
        self.assertEqual(one(cs, "ad_1@scope_2").observations[0].delivery_id, "d2")

    def test_pooling_same_arm_sums_without_double_counting(self):
        f = Fx().scope("scope_1").ad("ad_1")
        f.delivery("d1", "scope_1", "ad_1", spend=69.37).outcome("d1", 8).secondary("d1", 1, 20).arm("ab_1", "arm_02", "d1")
        f.delivery("d2", "scope_1", "ad_1", spend=46.25).outcome("d2", 19).secondary("d2", 1, 30).arm("ab_1", "arm_02", "d2")
        c = one(f.build(), "ad_1@scope_1")
        self.assertTrue(c.pooled and c.comparable)
        self.assertEqual(c.spend_usd, Decimal("115.62"))
        self.assertEqual(c.outcome.count, 27)
        self.assertEqual((c.secondary.numerator, c.secondary.denominator), (2, 50))
        self.assertEqual(c.secondary.rate_pct, Fraction(4))
        self.assertEqual(c.experiment_arms, (("ab_1", "arm_02"),))
        self.assertIn("pooled_same_arm", c.flags)
        self.assertEqual(len({o.delivery_id for o in c.observations}), len(c.observations))

    def test_superseded_report_is_not_double_counted(self):
        cs = Fx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1") \
            .outcome("d1", 228, rep="2026-05-16").outcome("d1", 108, rep="2026-05-18", definition="Signed review") \
            .secondary("d1", 1, 10).build()
        c = one(cs, "ad_1@scope_1")
        self.assertEqual(c.outcome.count, 108)
        roles = {(p.source_id, p.role) for p in c.provenance}
        self.assertIn(("o1", "outcome_superseded"), roles)
        self.assertIn(("o2", "outcome"), roles)


class ArmIdentity(unittest.TestCase):
    """Q1: distinct experiment arms are never pooled."""

    def _two(self, arm_a, arm_b):
        f = Fx().scope("scope_1").ad("ad_1")
        f.delivery("d1", "scope_1", "ad_1", spend=10.0).outcome("d1", 5).secondary("d1", 0, 5)
        f.delivery("d2", "scope_1", "ad_1", spend=20.0).outcome("d2", 9).secondary("d2", 1, 9)
        if arm_a:
            f.arm(*arm_a, "d1")
        if arm_b:
            f.arm(*arm_b, "d2")
        return one(f.build(), "ad_1@scope_1")

    def test_distinct_arms_same_comparison_not_pooled(self):
        c = self._two(("ab_1", "arm_01"), ("ab_1", "arm_02"))
        self.assertFalse(c.comparable)
        self.assertIsNone(c.spend_usd)
        self.assertEqual((c.outcome.state, c.outcome.count, c.outcome.reason),
                         (ValueState.UNAVAILABLE, None, "non_comparable_observations"))
        self.assertEqual(c.secondary.state, ValueState.UNAVAILABLE)
        self.assertEqual(c.experiment_arms, (("ab_1", "arm_01"), ("ab_1", "arm_02")))
        self.assertEqual([o.outcome_count for o in c.observations], [5, 9])  # observations preserved
        self.assertIn("non_comparable_observations", c.flags)

    def test_arm_delivery_and_untested_delivery_not_pooled(self):
        self.assertFalse(self._two(("ab_1", "arm_01"), None).comparable)

    def test_arms_of_different_comparisons_not_pooled(self):
        self.assertFalse(self._two(("ab_1", "arm_01"), ("ab_2", "arm_01")).comparable)

    def test_two_untested_deliveries_pool(self):
        c = self._two(None, None)
        self.assertTrue(c.pooled)
        self.assertEqual((c.spend_usd, c.outcome.count), (Decimal("30.0"), 14))
        self.assertIn("pooled_same_variant", c.flags)


class EvidenceStates(unittest.TestCase):
    def test_measured_zero_outcome_and_secondary(self):
        cs = Fx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1") \
            .outcome("d1", 0).secondary("d1", 0, 17).build()
        c = one(cs, "ad_1@scope_1")
        self.assertEqual((c.outcome.state, c.outcome.count), (ValueState.MEASURED_ZERO, 0))
        self.assertEqual((c.secondary.state, c.secondary.numerator, c.secondary.rate_pct),
                         (ValueState.MEASURED_ZERO, 0, Fraction(0)))
        self.assertTrue(c.outcome.state.settled)

    def test_pending_is_not_zero_and_keeps_denominator(self):
        cs = Fx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1") \
            .outcome("d1", None, settles="2026-06-09").secondary("d1", None, 28, settles="2026-06-06").build()
        c = one(cs, "ad_1@scope_1")
        self.assertEqual((c.outcome.state, c.outcome.count), (ValueState.PENDING, None))
        self.assertTrue(c.outcome.settles_after_deadline)
        self.assertEqual((c.secondary.state, c.secondary.numerator, c.secondary.denominator, c.secondary.rate_pct),
                         (ValueState.PENDING, None, 28, None))
        self.assertFalse(c.secondary.settles_after_deadline)
        self.assertIn("outcome_settles_after_deadline", c.flags)
        self.assertNotIn("secondary_settles_after_deadline", c.flags)

    def test_unavailable_differs_from_pending(self):
        cs = Fx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1").build()  # no reports at all
        c = one(cs, "ad_1@scope_1")
        self.assertEqual(c.outcome.state, ValueState.UNAVAILABLE)
        self.assertEqual(c.secondary.state, ValueState.UNAVAILABLE)
        self.assertEqual(c.outcome.pending_delivery_ids, ())

    def test_pending_report_after_cutoff_stays_pending(self):
        cs = Fx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1") \
            .outcome("d1", None, rep="2026-06-01", settles="2026-06-09").outcome("d1", 20, rep="2026-06-06") \
            .secondary("d1", 1, 10).build()
        self.assertEqual(one(cs, "ad_1@scope_1").outcome.state, ValueState.PENDING)

    def test_one_pending_observation_makes_pooled_candidate_pending(self):
        f = Fx().scope("scope_1").ad("ad_1")
        f.delivery("d1", "scope_1", "ad_1").outcome("d1", 8).secondary("d1", 1, 20).arm("ab_1", "arm_02", "d1")
        f.delivery("d2", "scope_1", "ad_1").outcome("d2", None, settles="2026-06-10").secondary("d2", 1, 30) \
            .arm("ab_1", "arm_02", "d2")
        c = one(f.build(), "ad_1@scope_1")
        self.assertEqual((c.outcome.state, c.outcome.count, c.outcome.pending_delivery_ids),
                         (ValueState.PENDING, None, ("d2",)))
        self.assertEqual(c.secondary.state, ValueState.MEASURED)  # each series aggregates independently

    def test_pending_beats_unavailable_in_pool(self):
        f = Fx().scope("scope_1").ad("ad_1")
        f.delivery("d1", "scope_1", "ad_1").outcome("d1", None, settles="2026-06-06")
        f.delivery("d2", "scope_1", "ad_1")  # nothing reported
        c = one(f.build(), "ad_1@scope_1")
        self.assertEqual((c.outcome.state, c.outcome.unavailable_delivery_ids), (ValueState.PENDING, ("d2",)))

    def test_mixed_review_windows_flagged(self):
        f = Fx().scope("scope_1").ad("ad_1")
        f.delivery("d1", "scope_1", "ad_1").outcome("d1", 1).secondary("d1", 1, 10, window=3)
        f.delivery("d2", "scope_1", "ad_1").outcome("d2", 1).secondary("d2", 1, 10, window=7)
        c = one(f.build(), "ad_1@scope_1")
        self.assertEqual(c.secondary.window_days, (3, 7))
        self.assertIn("mixed_secondary_windows", c.flags)


class CapsAndLimits(unittest.TestCase):
    def _cs(self, cap=None, limits=()):
        f = Fx().scope("scope_1", cap=cap).ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", 3) \
            .secondary("d1", 0, 3)
        for lim in limits:
            f.limit(*lim)
        return one(f.build(), "ad_1@scope_1")

    def test_missing_cap_is_uncapped_not_zero(self):
        c = self._cs(cap=None)
        self.assertIsNone(c.scope_cap_usd)
        self.assertFalse(c.scope_blocked)
        self.assertIn("uncapped_scope", c.flags)

    def test_explicit_zero_cap_is_blocked(self):
        c = self._cs(cap=0)
        self.assertEqual(c.scope_cap_usd, Decimal(0))
        self.assertTrue(c.scope_blocked)
        self.assertIn("scope_cap_zero", c.flags)

    def test_ad_limit_below_scope_cap_is_preserved(self):
        c = self._cs(cap=70, limits=[("l1", "scope_1", "ad_1", 55, "2026-06-05", "2026-06-05", 12)])
        self.assertEqual((c.scope_cap_usd, c.ad_limit.max_spend_usd, c.ad_limit.remaining_capacity),
                         (Decimal(70), Decimal(55), 12))
        self.assertIn(("l1", "limit_active"), {(p.source_id, p.role) for p in c.provenance})

    def test_blocked_and_scheduled_limits(self):
        c = self._cs(limits=[("l1", "scope_1", "ad_1", 93, "2026-06-01", "2026-06-01"),
                             ("l2", "scope_1", "ad_1", 0, "2026-06-04", "2026-06-04", 0),
                             ("l3", "scope_1", "ad_1", 125, "2026-06-09", "2026-06-05")])
        lim = c.ad_limit
        self.assertEqual((lim.active_limit_id, lim.blocked, lim.scheduled_limit_ids, lim.superseded_limit_ids),
                         ("l2", True, ("l3",), ("l1",)))
        self.assertIn("ad_limit_blocked", c.flags)
        self.assertIn("ad_limit_change_scheduled", c.flags)

    def test_limit_published_but_not_effective(self):
        c = self._cs(limits=[("l1", "scope_1", "ad_1", 40, "2026-06-08", "2026-06-05")])
        self.assertIsNone(c.ad_limit.active_limit_id)
        self.assertIsNone(c.ad_limit.max_spend_usd)
        self.assertIn("ad_limit_not_yet_effective", c.flags)

    def test_no_limit_rows(self):
        self.assertIsNone(self._cs().ad_limit)


class Exclusions(unittest.TestCase):
    def test_ineligible_scope_and_foreign_ads_excluded(self):
        f = Fx().scope("scope_1").scope("scope_2", eligible=0).ad("ad_1").ad("ad_p", source="peer") \
            .ad("ad_x", campaign="k9")
        f.delivery("d1", "scope_1", "ad_1").outcome("d1", 3)
        f.delivery("d2", "scope_2", "ad_1").outcome("d2", 50)      # stronger numbers, ineligible
        f.delivery("d3", "scope_1", "ad_p").outcome("d3", 99)      # peer ad in a client scope
        f.delivery("d4", "scope_1", "ad_x").outcome("d4", 99)      # other campaign's ad
        cs = f.build()
        self.assertEqual([c.candidate_id for c in cs.candidates], ["ad_1@scope_1"])
        self.assertEqual(sorted((e.ad_id, e.scope_id, e.reason) for e in cs.excluded),
                         [("ad_1", "scope_2", "scope_ineligible"), ("ad_p", "scope_1", "not_campaign_ad"),
                          ("ad_x", "scope_1", "not_campaign_ad")])

    def test_future_delivery_is_not_an_observation(self):
        f = Fx().scope("scope_1").ad("ad_1")
        f.delivery("d1", "scope_1", "ad_1").outcome("d1", 3)
        f.delivery("d2", "scope_1", "ad_1", date="2026-06-06").outcome("d2", 50, rep="2026-06-05")
        c = one(f.build(), "ad_1@scope_1")
        self.assertEqual([o.delivery_id for o in c.observations], ["d1"])
        self.assertEqual(c.outcome.count, 3)

    def test_no_deliveries_no_candidates(self):
        cs = Fx(budget="0").scope("scope_1").ad("ad_1").build()
        self.assertEqual((cs.candidates, cs.budget_usd), ((), Decimal(0)))


class Determinism(unittest.TestCase):
    def _build(self, order):
        f = Fx().scope("scope_10").scope("scope_2").ad("ad_10").ad("ad_9")
        for did, sid, aid in [("d10", "scope_10", "ad_10"), ("d9", "scope_2", "ad_9"), ("d2", "scope_2", "ad_10")]:
            f.delivery(did, sid, aid).outcome(did, 4).secondary(did, 0, 4)
        if not order:  # identical rows, every table in reverse input order
            f.rows = {k: list(reversed(v)) for k, v in f.rows.items()}
        return f.build()

    def test_natural_order_and_stable_digest(self):
        a, b = self._build(True), self._build(False)
        self.assertEqual([c.candidate_id for c in a.candidates],
                         ["ad_9@scope_2", "ad_10@scope_2", "ad_10@scope_10"])
        self.assertEqual(a.digest(), b.digest())
        self.assertEqual(a.digest(), self._build(True).digest())

    def test_digest_changes_with_evidence(self):
        base = Fx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", 4).build()
        other = Fx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", 5).build()
        self.assertNotEqual(base.digest(), other.digest())

    def test_to_dict_is_json_ready(self):
        import json
        cs = Fx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", 4) \
            .secondary("d1", 1, 3).build()
        d = json.loads(json.dumps(cs.to_dict()))
        self.assertEqual(d["candidates"][0]["secondary"]["rate_pct"], "100/3")
        self.assertEqual(Decimal(d["budget_usd"]), Decimal(100))


class Numeric(unittest.TestCase):
    def test_money_from_float_uses_shortest_repr(self):
        self.assertEqual(money(369.55), Decimal("369.55"))
        self.assertEqual(money(0.1) + money(0.2), Decimal("0.3"))
        self.assertIsNone(money(None))

    def test_round_half_up_at_boundary(self):
        self.assertEqual(round_half_up(Decimal("2.345")), Decimal("2.35"))
        self.assertEqual(round_half_up(Decimal("-2.345")), Decimal("-2.35"))
        self.assertEqual(round_half_up(Fraction(1645, 200)), Decimal("8.23"))   # 8.225 exactly
        self.assertEqual(round_half_up(Fraction(-1645, 200)), Decimal("-8.23"))
        self.assertEqual(round_half_up(Fraction(1, 3)), Decimal("0.33"))
        self.assertEqual(round_half_up(Fraction(9, 2), 0), Decimal("5"))
        self.assertEqual(round_half_up(Fraction(10, 1)), Decimal("10.00"))

    def test_percent_is_exact_at_threshold(self):
        self.assertEqual(percent(95, 100), Fraction(95))
        self.assertEqual(percent(1, 10), Fraction(10))      # exactly at a 10% limit, no float error
        with self.assertRaises(ZeroDivisionError):
            percent(0, 0)


if __name__ == "__main__":
    unittest.main()
