"""P2.1 decision metrics: synthetic and adversarial tests (no real data).

Every fixture is also run through the independent validator, so each test
checks the engine and the validator against each other on a known answer.
"""
import dataclasses
import os
import sys
import unittest
from decimal import Decimal
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from campaign_agent.allocation.numeric import round_half_up  # noqa: E402
from campaign_agent.dataset import Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402
from campaign_agent.allocation.constraints import evaluate  # noqa: E402
from campaign_agent.records import DataError  # noqa: E402
from campaign_agent.report import (Basis, MetricStatus, Rounding, ValueState, build_case_metrics,  # noqa: E402
                                   contract_entry, digest, validate_case_metrics)
from campaign_agent.report.rounding import display, financial, reported  # noqa: E402
from tests.test_constraints import CFx  # noqa: E402

FINANCE = ("Signed account finance terms for this full $135 booking. Contribution is $9.20 per qualifying order, "
           "after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this "
           "reservation only.")
BLOCK = "Signed indivisible booking for the next flight: $150 total."
BLOCK_Q = ("Book at most one complete block at its signed amount. For each block, divide its quoted budget by the "
           "historical spend on that ad and multiply by the qualifying outcomes from that same delivery. Round the "
           "projected count down to a whole outcome.")


def run(f):
    ds = Dataset.from_rows(f.rows, [f.req])
    ev = build_case_evidence(ds, "c1")
    cm = build_case_metrics(ev, evaluate(ds, ev))
    return ds, cm


def entry(f, cid="ad_1@scope_1", check=True):
    ds, cm = run(f)
    rep = validate_case_metrics(ds, cm)
    if check:
        assert rep.ok, rep.errors
    return cm.entry(cid)


def one(spend=10.0, outcomes=5, num=1, den=50, **req):
    return CFx().set(**req).scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1", spend=spend) \
        .outcome("d1", outcomes).secondary("d1", num, den)


class OutcomeStates(unittest.TestCase):
    def test_01_ordinary_nonzero_outcomes(self):
        e = entry(one(spend=10.0, outcomes=4))
        self.assertEqual((e.primary.name, e.primary.status, e.primary.exact, e.primary.reported),
                         ("cost_per_outcome", MetricStatus.CONFIRMED, Fraction(5, 2), Decimal("2.50")))
        self.assertEqual(e.metric("max_confirmed_outcomes").exact, 4)
        self.assertEqual(e.spend.reported, Decimal("10.0"))
        self.assertEqual(e.primary.basis, Basis.HISTORICAL)
        self.assertEqual(e.metric("net_value").status, MetricStatus.NOT_APPLICABLE)

    def test_02_zero_qualifying_outcomes_cpo_unavailable_never_zero(self):
        e = entry(one(outcomes=0))
        self.assertEqual((e.primary.status, e.primary.exact, e.primary.reason),
                         (MetricStatus.UNAVAILABLE, None, "zero_qualifying_outcomes"))
        q = e.qualifying_outcomes
        self.assertEqual((q.status, q.value_state, q.exact), (MetricStatus.CONFIRMED, ValueState.MEASURED_ZERO, 0))
        self.assertEqual(contract_entry(e)["primary"]["value"], None)
        self.assertEqual(contract_entry(e)["qualifying_outcomes"], 0)

    def test_03_pending_outcome_is_pending_not_zero(self):
        f = CFx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", None,
                                                                                      settles="2026-06-20") \
            .secondary("d1", 1, 50)
        e = entry(f)
        for m in (e.primary, e.qualifying_outcomes, e.metric("max_confirmed_outcomes")):
            self.assertEqual((m.status, m.exact, m.reported), (MetricStatus.PENDING, None, None))
        self.assertIn("2026-06-20", e.primary.detail)
        self.assertIn("after the decision deadline", e.primary.detail)

    def test_09_missing_value_terms_net_value_unavailable(self):
        e = entry(one(objective="net_value"))
        self.assertEqual((e.primary.name, e.primary.status, e.primary.reason),
                         ("net_value", MetricStatus.UNAVAILABLE, "value_terms_missing"))

    def test_request_outcome_value_net_value(self):
        e = entry(one(spend=10.0, outcomes=4, objective="net_value", outcome_value_usd="6.5"))
        self.assertEqual((e.primary.exact, e.primary.reported), (Fraction(16), Decimal("16.00")))
        self.assertIn("outcome_value_usd", e.primary.formula)

    def test_measured_zero_outcomes_net_value_is_minus_spend(self):
        e = entry(one(spend=12.5, outcomes=0, objective="net_value", outcome_value_usd="6"))
        self.assertEqual((e.primary.status, e.primary.exact), (MetricStatus.CONFIRMED, Fraction(-25, 2)))


class SecondaryStates(unittest.TestCase):
    def test_04_measured_zero_numerator_is_valid(self):
        e = entry(one(num=0, den=50))
        s = e.secondary
        self.assertEqual((s.rate.status, s.rate.value_state, s.rate.exact, s.rate.reported, s.meets_limit),
                         (MetricStatus.CONFIRMED, ValueState.MEASURED_ZERO, 0, Decimal("0.00"), True))
        self.assertEqual((s.numerator, s.denominator), (0, 50))

    def test_05_missing_or_zero_denominator_unavailable(self):
        e = entry(one(num=3, den=None))
        self.assertEqual((e.secondary.rate.status, e.secondary.rate.reason, e.secondary.meets_limit),
                         (MetricStatus.UNAVAILABLE, "missing_denominator", None))
        e = entry(one(num=3, den=0))
        self.assertEqual((e.secondary.rate.status, e.secondary.rate.reason), (MetricStatus.UNAVAILABLE,
                                                                            "zero_denominator"))

    def test_pending_secondary_keeps_denominator_and_null_meets(self):
        f = CFx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", 5) \
            .secondary("d1", None, 40, settles="2026-06-06")
        s = entry(f).secondary
        self.assertEqual((s.rate.status, s.rate.exact, s.denominator, s.meets_limit),
                         (MetricStatus.PENDING, None, 40, None))
        self.assertEqual(s.rate.detail, "Expected 2026-06-06")

    def test_secondary_denominator_is_never_the_outcome_count(self):
        e = entry(one(outcomes=7, num=2, den=80))
        self.assertEqual((e.secondary.numerator, e.secondary.denominator, e.secondary.rate.exact),
                         (2, 80, Fraction(5, 2)))


class Rounding_D1(unittest.TestCase):
    def test_06_reported_metrics_round_half_even(self):
        e = entry(one(spend=41.0, outcomes=8))                     # 41 / 8 = 5.125
        self.assertEqual((e.primary.exact, e.primary.reported), (Fraction(41, 8), Decimal("5.12")))
        self.assertEqual(e.primary.rounding, Rounding.REPORTED_HALF_EVEN)
        e = entry(one(num=1, den=32))                              # 3.125 %
        self.assertEqual(e.secondary.rate.reported, Decimal("3.12"))
        for x, want in ((Fraction(5125, 1000), "5.12"), (Fraction(9125, 1000), "9.12"), (Fraction(9875, 1000), "9.88"),
                        (Fraction(-5125, 1000), "-5.12"), (Fraction(1, 3), "0.33"), (Fraction(2, 3), "0.67"),
                        (Decimal("6"), "6.00"), (0, "0.00")):
            self.assertEqual(reported(x), Decimal(want), x)
        self.assertEqual(display(Decimal("6.00")), "6")
        self.assertEqual(display(Decimal("2.80")), "2.8")

    def test_07_financial_boundary_rounds_half_up_and_p11_unchanged(self):
        x = Fraction(5125, 1000)
        self.assertEqual(financial(x), Decimal("5.13"))
        self.assertEqual(round_half_up(x), Decimal("5.13"))      # the P1.1 function itself is unchanged
        self.assertEqual(reported(x), Decimal("5.12"))            # same number, reported-metric convention
        self.assertEqual(financial(Fraction(-5125, 1000)), Decimal("-5.13"))
        self.assertIsNone(reported(None))
        with self.assertRaises(TypeError):
            reported(5.125)                                       # floats are refused, never rounded

    def test_08_threshold_uses_unrounded_rate(self):
        e = entry(one(num=10001, den=100000))                    # 10.001 % shows as 10.00 but exceeds 10
        self.assertEqual(e.secondary.rate.reported, Decimal("10.00"))
        self.assertIs(e.secondary.meets_limit, False)
        e = entry(one(num=10, den=100))                           # exactly at the limit: inclusive
        self.assertIs(e.secondary.meets_limit, True)
        e = entry(one(num=99999, den=1000000, secondary_operator=">=", secondary_limit_pct="10"))  # 9.9999 -> 10.00
        self.assertEqual(e.secondary.rate.reported, Decimal("10.00"))
        self.assertIs(e.secondary.meets_limit, False)


class ValueTermsD6(unittest.TestCase):
    def finance(self, incentive="0.55", reason=FINANCE, q="q"):
        return CFx().set(objective="net_value", incentive_cost_usd=incentive).q(q).scope("scope_1").ad("ad_1") \
            .delivery("d1", "scope_1", "ad_1", spend=100.0).outcome("d1", 20).secondary("d1", 1, 50) \
            .limit("l1", "scope_1", "ad_1", 135, reason=reason)

    def test_10_valid_contribution_less_incentive_once(self):
        e = entry(self.finance())
        self.assertEqual(e.primary.exact, (Fraction(Decimal("9.20")) - Fraction(Decimal("0.55"))) * 20 - 100)
        self.assertEqual(e.primary.reported, Decimal("73.00"))
        inputs = dict(e.primary.inputs)
        self.assertEqual((inputs["incentive_basis"], inputs["terms_source"]), ("before_incentive", "limit_terms"))
        self.assertIn("l1", e.primary.source_ids)
        self.assertIn("net_value", next(r for r in e.evidence if r.source_id == "l1").supports)

    def test_question_terms_already_reflect_credits_without_incentive(self):
        q = ("The signed contribution terms published and effective on 2026-06-01 are $22 per qualifying unit for "
             "ad_1 and $25 for ad_2. These amounts already reflect returns and offer credits.")
        f = CFx().set(objective="net_value").q(q).scope("scope_1").ad("ad_1") \
            .delivery("d1", "scope_1", "ad_1", spend=100.0).outcome("d1", 10).secondary("d1", 1, 50)
        e = entry(f)
        self.assertEqual((e.primary.exact, e.primary.reason), (Fraction(120), "contribution_terms"))

    def test_11_terms_published_after_cutoff_not_used(self):
        q = ("The signed contribution terms published and effective on 2026-06-20 are $22 per qualifying unit for "
             "ad_1 and $25 for ad_2.")
        f = CFx().set(objective="net_value").q(q).scope("scope_1").ad("ad_1") \
            .delivery("d1", "scope_1", "ad_1", spend=100.0).outcome("d1", 10).secondary("d1", 1, 50)
        e = entry(f)
        self.assertEqual((e.primary.status, e.primary.exact, e.primary.reason),
                         (MetricStatus.UNAVAILABLE, None, "value_terms_not_effective"))
        # a limit row whose terms take effect after as_of is scheduled, never a value source
        e = entry(self.finance().limit("l2", "scope_1", "ad_1", 135, eff="2026-06-30", reason=FINANCE.replace(
            "9.20", "50.00")))
        self.assertEqual(dict(e.primary.inputs)["contribution_per_outcome"], "9.20")
        self.assertEqual([r.role for r in e.evidence if r.source_id == "l2"], ["limit_scheduled"])

    def test_12_double_counting_protection(self):
        # amount stated net of the incentive: the incentive is not subtracted again
        q = ("The signed contribution terms published and effective on 2026-06-01 are $22 per qualifying unit for "
             "ad_1 and $25 for ad_2. These amounts are net of the per-order incentive.")
        f = CFx().set(objective="net_value", incentive_cost_usd="2").q(q).scope("scope_1").ad("ad_1") \
            .delivery("d1", "scope_1", "ad_1", spend=100.0).outcome("d1", 10).secondary("d1", 1, 50)
        e = entry(f)
        self.assertEqual((e.primary.exact, e.primary.reason), (Fraction(120), "contribution_already_net_of_incentive"))
        self.assertTrue(any(x.startswith("value_term_differs_from_p12") for x in e.flags))
        # incentive with no stated basis: withheld rather than guessed
        q2 = q.replace(" These amounts are net of the per-order incentive.", "")
        e = entry(CFx().set(objective="net_value", incentive_cost_usd="2").q(q2).scope("scope_1").ad("ad_1")
                  .delivery("d1", "scope_1", "ad_1", spend=100.0).outcome("d1", 10).secondary("d1", 1, 50))
        self.assertEqual((e.primary.status, e.primary.reason), (MetricStatus.UNAVAILABLE, "incentive_basis_unstated"))
        # request value and incentive together: never combined
        e = entry(one(objective="net_value", outcome_value_usd="6", incentive_cost_usd="1"))
        self.assertEqual((e.primary.status, e.primary.reason), (MetricStatus.UNAVAILABLE, "incentive_basis_unstated"))
        # contradictory basis wording
        e = entry(self.finance(reason=FINANCE.replace("reservation only.", "reservation only, net of the incentive.")))
        self.assertEqual((e.primary.status, e.primary.reason),
                         (MetricStatus.UNAVAILABLE, "incentive_basis_contradictory"))


class Projections_D5(unittest.TestCase):
    def block(self):
        return CFx().q(BLOCK_Q).scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1", spend=97.0) \
            .outcome("d1", 7).secondary("d1", 1, 50).limit("l1", "scope_1", "ad_1", 150, reason=BLOCK)

    def test_13_historical_and_projected_are_separate(self):
        e = entry(self.block())
        self.assertEqual((e.qualifying_outcomes.exact, e.primary.exact), (7, Fraction(97, 7)))
        for m in (e.spend, e.qualifying_outcomes, e.primary, e.secondary.rate) + e.historical:
            self.assertIs(m.basis, Basis.HISTORICAL)
            self.assertIsNot(m.status, MetricStatus.PROJECTED)
        (p,) = e.projections
        self.assertEqual((p.price_usd, p.outcomes.exact, p.outcomes.status, p.outcomes.basis),
                         (Decimal("150"), 10, MetricStatus.PROJECTED, Basis.PROJECTED))   # floor(150*7/97)=10
        self.assertTrue(p.outcomes.assumptions and p.outcomes.limitations)
        self.assertIn("floor", p.outcomes.formula)
        self.assertIn("l1", p.source_ids)
        self.assertNotIn("projected", contract_entry(e)["primary"]["status"])

    def test_projection_net_value_financial_and_unstated_rule_unavailable(self):
        f = ValueTermsD6().finance()                          # finance terms, but no projection sentence
        (p,) = entry(f).projections
        self.assertEqual((p.outcomes.status, p.outcomes.reason), (MetricStatus.UNAVAILABLE, "projection_rule_unstated"))
        self.assertEqual(p.net_value.status, MetricStatus.UNAVAILABLE)
        q = ("The reservations are full-budget alternatives. For each, project whole qualifying outcomes by "
             "multiplying its reservation price by historical outcomes per historical ad dollar and rounding down.")
        (p,) = entry(ValueTermsD6().finance(q=q)).projections
        self.assertEqual(p.outcomes.exact, 27)                # floor(135*20/100)
        self.assertEqual((p.net_value.exact, p.net_value.rounding), (Fraction(Decimal("8.65")) * 27 - 135,
                                                                     Rounding.FINANCIAL_HALF_UP))
        self.assertEqual(p.net_value.reported, Decimal("98.55"))

    def test_projection_requires_settled_history(self):
        f = CFx().q(BLOCK_Q).scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1", spend=97.0) \
            .outcome("d1", None, settles="2026-06-09").secondary("d1", 1, 50) \
            .limit("l1", "scope_1", "ad_1", 150, reason=BLOCK)
        (p,) = entry(f).projections
        self.assertEqual((p.outcomes.status, p.outcomes.exact, p.outcomes.reason),
                         (MetricStatus.UNAVAILABLE, None, "historical_outcomes_pending"))


class EvidenceAndTime(unittest.TestCase):
    def test_14_late_published_evidence_excluded(self):
        f = one(outcomes=4).outcome("d1", 40, rep="2026-06-10").secondary("d1", 9, 50, rep="2026-06-11")
        e = entry(f)
        self.assertEqual((e.qualifying_outcomes.exact, e.secondary.numerator), (4, 1))
        cited = {r.source_id for r in e.evidence}
        self.assertNotIn("o3", cited)
        self.assertNotIn("s4", cited)
        self.assertIn("outcome_reports_after_cutoff_ignored:1", e.flags)
        self.assertIn("secondary_reports_after_cutoff_ignored:1", e.flags)

    def test_15_superseding_reports_and_pooled_deliveries(self):
        f = CFx().scope("scope_1").ad("ad_1") \
            .delivery("d1", "scope_1", "ad_1", spend=30.0).outcome("d1", 3, rep="2026-05-25") \
            .outcome("d1", 5, rep="2026-05-28").secondary("d1", 1, 40) \
            .delivery("d2", "scope_1", "ad_1", spend=20.0).outcome("d2", 5).secondary("d2", 0, 60)
        e = entry(f)
        self.assertEqual((e.qualifying_outcomes.exact, e.spend.exact, e.primary.exact), (10, 50, 5))
        self.assertEqual((e.secondary.numerator, e.secondary.denominator), (1, 100))
        roles = {(r.source_id, r.role) for r in e.evidence}
        self.assertIn(("o1", "superseded"), roles)
        self.assertIn(("o2", "used"), roles)
        self.assertEqual({r.source_id for r in e.evidence if r.table == "delivery_report"}, {"d1", "d2"})
        self.assertIn("pooled_same_variant", e.flags)

    def test_nonqualifying_record_excluded_and_cited_as_such(self):
        f = one(outcomes=4).outcome("d1", 99, rep="2026-05-30", definition="operational dashboard export")
        e = entry(f)
        self.assertEqual(e.qualifying_outcomes.exact, 4)
        self.assertIn(("o3", "excluded_nonqualifying"), {(r.source_id, r.role) for r in e.evidence})

    def test_16_evidence_reference_completeness(self):
        e = entry(one())
        ids = {r.source_id for r in e.evidence}
        self.assertTrue({"c1", "scope_1", "d1", "o1", "s2"} <= ids)
        for m in (e.spend, e.qualifying_outcomes, e.primary, e.secondary.rate):
            self.assertTrue(m.source_ids and set(m.source_ids) <= ids, m.name)
            self.assertTrue(m.formula)
        for r in e.evidence:
            self.assertTrue(r.table and r.role)
        used = [r for r in e.evidence if r.role == "used" and r.table != "delivery_report"]
        self.assertTrue(all(r.record_date for r in used))
        self.assertEqual((e.case_id, e.as_of.isoformat(), e.decision_deadline.isoformat()),
                         ("c1", "2026-06-05", "2026-06-07"))

    def test_17_deterministic_output_and_digest(self):
        _, a = run(one())
        _, b = run(one())
        self.assertEqual(digest(a), digest(b))
        _, c = run(one(spend=11.0))
        self.assertNotEqual(digest(a), digest(c))

    def test_18_malformed_and_contradictory_inputs(self):
        e = entry(one(num=60, den=50), check=False)            # numerator exceeds denominator
        self.assertEqual((e.secondary.rate.status, e.secondary.rate.reason, e.secondary.meets_limit),
                         (MetricStatus.UNAVAILABLE, "contradictory_input", None))
        self.assertTrue(any(x.startswith("invalid_input:secondary_numerator_exceeds") for x in e.flags))
        e = entry(one(outcomes=-2), check=False)                # negative count
        self.assertEqual((e.qualifying_outcomes.status, e.primary.status, e.primary.exact),
                         (MetricStatus.UNAVAILABLE, MetricStatus.UNAVAILABLE, None))
        ds, cm = run(one(outcomes=-2))
        self.assertTrue(validate_case_metrics(ds, cm).ok)       # validator accepts only withheld values
        # deliveries in different experiment arms are never pooled
        f = CFx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", 5) \
            .secondary("d1", 1, 50).delivery("d2", "scope_1", "ad_1").outcome("d2", 5).secondary("d2", 1, 50) \
            .arm("ab1", "A", "d1").arm("ab1", "B", "d2")
        e = entry(f)
        self.assertEqual((e.spend.status, e.primary.status, e.primary.reason),
                         (MetricStatus.UNAVAILABLE, MetricStatus.UNAVAILABLE, "non_comparable_observations"))
        # duplicate record IDs are rejected at load time (P0), before any metric
        f = one()
        f.rows["outcome_reports"].append(dict(f.rows["outcome_reports"][0]))
        with self.assertRaises(DataError):
            Dataset.from_rows(f.rows, [f.req])


class ValidatorIsIndependent(unittest.TestCase):
    """Tampered metrics must be caught: the validator does not trust the engine."""

    def tamper(self, f, fn):
        ds, cm = run(f)
        e = fn(cm.entries[0])
        bad = dataclasses.replace(cm, entries=(e,) + cm.entries[1:])
        return validate_case_metrics(ds, bad)

    def test_wrong_rounding_detected(self):
        rep = self.tamper(one(spend=41.0, outcomes=8), lambda e: dataclasses.replace(
            e, historical=(dataclasses.replace(e.historical[0], reported=Decimal("5.13")),) + e.historical[1:]))
        self.assertFalse(rep.ok)
        self.assertTrue(any("half-even" in x for x in rep.errors))

    def test_pending_relabelled_confirmed_detected(self):
        f = CFx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", None) \
            .secondary("d1", 1, 50)
        rep = self.tamper(f, lambda e: dataclasses.replace(e, qualifying_outcomes=dataclasses.replace(
            e.qualifying_outcomes, status=MetricStatus.CONFIRMED, exact=Fraction(0), reported=Decimal(0))))
        self.assertFalse(rep.ok)

    def test_flipped_meets_limit_detected(self):
        rep = self.tamper(one(num=10001, den=100000), lambda e: dataclasses.replace(
            e, secondary=dataclasses.replace(e.secondary, meets_limit=True)))
        self.assertTrue(any("unrounded" in x for x in rep.errors))

    def test_projection_labelled_historical_detected(self):
        def relabel(e):
            p = e.projections[0]
            return dataclasses.replace(e, projections=(dataclasses.replace(
                p, outcomes=dataclasses.replace(p.outcomes, basis=Basis.HISTORICAL)),))
        self.assertFalse(self.tamper(Projections_D5().block(), relabel).ok)

    def test_missing_evidence_reference_detected(self):
        rep = self.tamper(one(), lambda e: dataclasses.replace(
            e, evidence=tuple(r for r in e.evidence if r.table != "outcome_reports")))
        self.assertTrue(any("outcome records used" in x for x in rep.errors))

    def test_wrong_secondary_denominator_detected(self):
        rep = self.tamper(one(outcomes=7, num=2, den=80), lambda e: dataclasses.replace(
            e, secondary=dataclasses.replace(e.secondary, denominator=7)))
        self.assertFalse(rep.ok)


if __name__ == "__main__":
    unittest.main()
