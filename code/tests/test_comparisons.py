"""P2.2 A/B comparison engine: synthetic and adversarial tests (no real data).

Every fixture is also checked by the independent validator (``run(...)``).
"""
import dataclasses
import os
import sys
import unittest
from decimal import Decimal
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from campaign_agent.allocation.constraints import evaluate  # noqa: E402
from campaign_agent.allocation.optimizer import optimize  # noqa: E402
from campaign_agent.dataset import Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402
from campaign_agent.report import (MetricStatus, build_case_comparisons, build_case_metrics,  # noqa: E402
                                   comparison_contract_entry, comparisons_digest, validate_case_comparisons)
from campaign_agent.report.comparisons import BANNED_CAUSAL  # noqa: E402
from tests.test_constraints import CFx, CONTAMINATED, VERIFIED  # noqa: E402

CTRL = "This is the Brand control in Boston. The attachment changed from video to text only."
TREAT = "This is the Brand treatment in Boston. Arm B contains the change."
CONFOUNDED = "The product image changed in both cup composition and featured flavor."
UNVERIFIED = ("The planned comparison changed the presentation. Use the ad catalog and the delivery playback window "
              "to verify the treatment.")
HELD = "Both arms shared copy, CTA label, offer, audience, placement, delivery dates, and total arm spend."
POOL_OK = VERIFIED + " The assigned treatment has multiple deliveries."


def ab(spend=(50.0, 50.0), q=(10, 15), sec=((1, 50), (1, 50)), method=(VERIFIED, VERIFIED), changed=(CTRL, TREAT),
       held=HELD, arms=("arm_01", "arm_02"), **req):
    f = CFx().set(**req).scope("scope_1").ad("ad_1").ad("ad_2")
    for i, aid in enumerate(("ad_1", "ad_2")):
        did = f"d{i + 1}"
        f.delivery(did, "scope_1", aid, spend=spend[i]).outcome(did, q[i]).secondary(did, *sec[i])
    for i, arm in enumerate(arms):
        f.arm("ab1", arm, f"d{i + 1}", method=method[i], changed=changed[i])
        f.rows["ab_tests"][-1]["held_fixed"] = held
    return f


def run(f, check=True):
    ds = Dataset.from_rows(f.rows, [f.req])
    ev = build_case_evidence(ds, "c1")
    cc = evaluate(ds, ev)
    cs = build_case_comparisons(ev, cc, build_case_metrics(ev, cc))
    rep = validate_case_comparisons(ds, cc, cs)
    if check:
        assert rep.ok, rep.errors
    return ds, cc, cs, rep


def one(f):
    return run(f)[2].analyses[0]


class Grades(unittest.TestCase):
    def test_reliable_comparison(self):
        x = one(ab())
        self.assertEqual((x.grade, x.claim_level, x.status), ("reliable", "single_element_credit", "analyzed"))
        self.assertEqual(x.varied, ("attachment (video versus text only)",))
        self.assertEqual(x.held_fixed, ("copy", "CTA", "offer", "audience", "placement", "delivery dates", "spend"))
        self.assertEqual((x.orientation, x.reference_arm, x.arm("arm_01").role), ("control_to_treatment", "arm_01",
                                                                                  "control"))
        self.assertEqual(x.difference("qualifying_outcomes_difference").exact, 5)
        self.assertEqual(x.difference("outcome_lift_pct").reported, Decimal("50.00"))
        self.assertEqual(x.difference("cost_per_outcome_difference").exact, Fraction(50, 15) - 5)
        self.assertTrue(x.finding.startswith("The randomized test isolates attachment"))
        self.assertEqual(x.unavailable_conclusions, ())

    def test_contaminated_experiment(self):
        x = one(ab(method=(VERIFIED, CONTAMINATED)))
        self.assertEqual((x.grade, x.claim_level), ("contaminated", "raw_numbers_only"))
        self.assertIn("refill delivery under the treatment label", x.finding)
        self.assertIn("cannot be credited", x.finding)
        self.assertTrue(any(u.startswith("credited difference") for u in x.unavailable_conclusions))

    def test_confounded_experiment(self):
        x = one(ab(changed=("This is the Brand control in Boston. " + CONFOUNDED, TREAT)))
        self.assertEqual((x.grade, x.claim_level), ("confounded", "as_tested_only"))
        self.assertEqual(x.varied, ("cup composition", "featured flavor"))
        self.assertIn("changed together, so the difference cannot be credited to any single element", x.finding)
        self.assertEqual(x.difference("outcome_lift_pct").reported, Decimal("50.00"))    # observed, as tested

    def test_incomplete_experiment_pending_evidence(self):
        f = ab()
        f.rows["secondary_reports"][-1].update(numerator=None, settles_on="2026-06-20")
        x = one(f)
        self.assertEqual((x.grade, x.claim_level), ("incomplete", "settled_parts_only"))
        sd = x.difference("secondary_difference_pp")
        self.assertEqual((sd.status, sd.exact), (MetricStatus.PENDING, None))
        self.assertEqual(x.arm("arm_02").meets_limit, None)
        self.assertIn("and its m is pending until 2026-06-20, after the decision deadline", x.finding)
        self.assertIn("Results pending after the decision deadline cannot be used", x.finding)
        self.assertEqual(x.difference("outcome_lift_pct").status, MetricStatus.CONFIRMED)  # settled part stays

    def test_pending_outcome_counts(self):
        f = ab()
        f.rows["outcome_reports"][0].update(count=None, settles_on="2026-06-06")
        x = one(f)
        self.assertEqual(x.grade, "incomplete")
        self.assertEqual(x.difference("qualifying_outcomes_difference").status, MetricStatus.PENDING)
        self.assertEqual(x.difference("outcome_lift_pct").status, MetricStatus.PENDING)
        self.assertIn("with qualifying outcomes pending until 2026-06-06", x.finding)
        self.assertNotIn("after the decision deadline", x.finding)

    def test_unverified_treatment_keeps_grade_and_reports_catalog(self):
        f = ab(changed=(UNVERIFIED, UNVERIFIED))
        f.rows["ads"][0].update(cta="Learn More")
        f.rows["ads"][1].update(cta="Install Now")
        f.rows["video_segment_metrics"].append(dict(segment_report_id="seg1", delivery_id="d1", segment_start_ms=0,
                                                    segment_end_ms=3900, playbacks_at_start=10, playbacks_at_end=5,
                                                    cta_clicks=1, reported_on="2026-06-01"))
        x = one(f)
        self.assertEqual((x.grade, x.claim_level), ("treatment_unverified", "descriptive_only"))
        self.assertEqual({(c.arm_id, c.cta) for c in x.catalog}, {("arm_01", "Learn More"), ("arm_02", "Install Now")})
        self.assertEqual(next(c for c in x.catalog if c.arm_id == "arm_01").played_window_ms, (0, 3900))
        self.assertIn(("video_segment_metrics", "seg1"), {(r.table, r.source_id) for r in x.evidence})
        self.assertIn("not verified", x.finding)

    def test_missing_arm(self):
        f = ab()
        f.rows["ab_tests"].pop()
        x = one(f)
        self.assertEqual((x.claim_level, x.claim_modifiers), ("no_comparison", ("missing_arm",)))
        self.assertEqual(next(c for c in x.checks if c.name == "two_arms").result, "fail")
        self.assertEqual(x.differences, ())
        self.assertIn("so no comparison can be made", x.finding)


class SpendAndValues(unittest.TestCase):
    def test_unequal_spend_suppresses_lift_keeps_cpo(self):
        x = one(ab(spend=(50.0, 60.0)))
        self.assertEqual(next(c for c in x.checks if c.name == "equal_spend").result, "fail")
        self.assertEqual(x.grade, "reliable")                             # grade untouched
        self.assertEqual((x.claim_level, x.claim_modifiers), ("descriptive_only", ("unequal_arm_spend",)))
        lift = x.difference("outcome_lift_pct")
        self.assertEqual((lift.status, lift.reason), (MetricStatus.NOT_APPLICABLE, "unequal_spend_lift_suppressed"))
        self.assertEqual(x.difference("cost_per_outcome_difference").exact, Fraction(4) - Fraction(5))
        self.assertIn("Arm spend differs ($50.00 versus $60.00)", x.finding)
        self.assertFalse(x.finding.startswith("The randomized test isolates"))
        self.assertIn("outcome-count lift: arm spend differs", x.unavailable_conclusions)

    def test_zero_outcomes_in_reference_arm(self):
        x = one(ab(q=(0, 6)))
        self.assertEqual(x.arm("arm_01").cost_per_outcome.status, MetricStatus.UNAVAILABLE)
        self.assertEqual(x.arm("arm_01").qualifying_outcomes.exact, 0)
        lift = x.difference("outcome_lift_pct")
        self.assertEqual((lift.status, lift.reason), (MetricStatus.UNAVAILABLE, "zero_outcomes_in_reference_arm"))
        self.assertEqual(x.difference("qualifying_outcomes_difference").exact, 6)
        self.assertEqual(x.difference("cost_per_outcome_difference").status, MetricStatus.UNAVAILABLE)

    def test_rounding_and_denominators(self):
        x = one(ab(q=(8, 12), sec=((1, 32), (2, 50))))
        a1, a2 = x.arm("arm_01"), x.arm("arm_02")
        self.assertEqual((a1.numerator, a1.denominator, a1.secondary_rate.reported), (1, 32, Decimal("3.12")))  # 3.125
        self.assertEqual((a2.numerator, a2.denominator), (2, 50))
        self.assertNotEqual(a1.denominator, a1.qualifying_outcomes.exact)
        pp = x.difference("secondary_difference_pp")
        self.assertEqual((pp.exact, pp.reported), (Fraction(7, 8), Decimal("0.88")))             # 4 - 3.125
        self.assertEqual(a1.cost_per_outcome.reported, Decimal("6.25"))
        self.assertEqual(x.difference("cost_per_outcome_difference").reported, Decimal("-2.08"))  # 50/12 - 50/8

    def test_net_value_arm_uses_its_own_candidate_terms(self):
        x = one(ab(objective="net_value", outcome_value_usd="10"))
        self.assertEqual(x.arm("arm_01").primary.exact, 10 * 10 - 50)
        self.assertEqual(x.difference("net_value_difference").exact, 50)

    def test_small_samples_are_cautions_only(self):
        x = one(ab(q=(8, 12), sec=((1, 25), (1, 25))))
        self.assertEqual(x.arm("arm_01").cautions, ("small_sample_outcomes:8<20", "small_sample_denominator:25<30"))
        self.assertEqual((x.grade, x.claim_level), ("reliable", "single_element_credit"))


class ArmsAndPooling(unittest.TestCase):
    def pooled(self, method):
        f = ab(method=(VERIFIED, method))
        f.delivery("d3", "scope_1", "ad_2", spend=0.0).outcome("d3", 2).secondary("d3", 0, 20)
        f.arm("ab1", "arm_02", "d3", method=method, changed=TREAT)
        f.rows["ab_tests"][-1]["held_fixed"] = HELD
        f.rows["delivery_report"][0]["spend_usd"] = 50.0
        return f

    def test_verified_pooling_combines_the_arm(self):
        x = one(self.pooled(POOL_OK))
        a2 = x.arm("arm_02")
        self.assertEqual((a2.combined, a2.combine_reason, a2.qualifying_outcomes.exact), (True, "pooling_verified", 17))
        self.assertEqual(len(a2.deliveries), 2)

    def test_unverified_pooling_is_reported_per_delivery(self):
        x = one(self.pooled(VERIFIED))
        a2 = x.arm("arm_02")
        self.assertEqual((a2.combined, a2.combine_reason, a2.qualifying_outcomes.exact), (False, "pooling_unverified",
                                                                                          None))
        self.assertEqual([d.qualifying_outcomes.exact for d in a2.deliveries], [15, 2])
        self.assertEqual(x.differences, ())
        self.assertIn("arm_not_combinable", x.claim_modifiers)

    def test_outside_scope_delivery_never_pooled(self):
        f = ab()
        f.scope("scope_x", eligible=0).delivery("d9", "scope_x", "ad_2", spend=5.0).outcome("d9", 50) \
            .secondary("d9", 0, 40)
        f.arm("ab1", "arm_02", "d9", changed=TREAT)
        x = one(f)
        self.assertEqual(x.grade, "contaminated")
        a2 = x.arm("arm_02")
        self.assertFalse(a2.combined)
        self.assertTrue(next(d for d in a2.deliveries if d.delivery_id == "d9").outside_roster_or_scope)
        self.assertIn("d9 (outside the assigned roster or eligible scope) spent $5.00 for 50 qualifying outcomes", x.finding)

    def test_unlabelled_arms_oriented_by_arm_id(self):
        x = one(ab(changed=("The attachment changed from video to text only.", "Arm B contains the change.")))
        self.assertEqual({a.role for a in x.arms}, {"unlabelled"})
        self.assertEqual((x.orientation, x.reference_arm, x.other_arm), ("arm_01_to_arm_02", "arm_01", "arm_02"))
        self.assertTrue(any("no control is inferred" in lim for lim in x.limitations))
        self.assertIn("arm_01 spent $50.00 for 10 qualifying outcomes", x.finding)
        self.assertIn("arm_02 had 50% more qualifying outcomes than arm_01", x.finding)

    def test_unlabelled_order_is_not_a_role_even_when_arm_02_listed_first(self):
        x = one(ab(changed=("Arm B contains the change.", "The attachment changed from video to text only."),
                   arms=("arm_02", "arm_01")))
        self.assertEqual((x.reference_arm, x.arm("arm_02").role), ("arm_01", "unlabelled"))


class TimeAndEvidence(unittest.TestCase):
    def test_comparison_published_after_cutoff_is_hidden(self):
        f = ab()
        f.rows["ab_tests"][-1]["reported_on"] = "2026-06-10"
        _, _, cs, _ = run(f)
        self.assertEqual((cs.analyses, cs.hidden_after_cutoff), ((), 1))

    def test_outcome_published_after_cutoff_ignored(self):
        f = ab().outcome("d1", 99, rep="2026-06-10")
        x = one(f)
        self.assertEqual(x.arm("arm_01").qualifying_outcomes.exact, 10)
        self.assertNotIn("o5", {r.source_id for r in x.evidence})

    def test_evidence_reference_integrity(self):
        x = one(ab())
        cited = {(r.table, r.source_id, r.delivery_id) for r in x.evidence}
        for need in (("ab_tests", "ab1", "d1"), ("ab_tests", "ab1", "d2"), ("delivery_report", "d1", "d1"),
                     ("outcome_reports", "o1", "d1"), ("secondary_reports", "s2", "d1"),
                     ("marketing_requests", "c1", None)):
            self.assertIn(need, cited)
        for r in x.evidence:
            self.assertTrue(r.table and r.role and r.source_id)

    def test_deterministic_and_allocation_isolated(self):
        ds = Dataset.from_rows(ab().rows, [ab().req])
        ev = build_case_evidence(ds, "c1")
        cc = evaluate(ds, ev)
        before = (cc.digest(), optimize(cc).digest())
        a = build_case_comparisons(ev, cc, build_case_metrics(ev, cc))
        b = build_case_comparisons(ev, cc, build_case_metrics(ev, cc))
        self.assertEqual(comparisons_digest(a), comparisons_digest(b))
        self.assertEqual((cc.digest(), optimize(cc).digest()), before)   # comparisons never touch P1.2 / P1.3
        self.assertNotEqual(comparisons_digest(a), comparisons_digest(run(ab(q=(10, 16)))[2]))

    def test_contract_view(self):
        e = comparison_contract_entry(one(ab()))
        self.assertEqual((e["status"], e["comparison_id"], e["arms"]), ("analyzed", "ab1", ["arm_01", "arm_02"]))
        self.assertEqual([a["qualifying_outcomes"]["value"] for a in e["arm_results"]], [10, 15])
        self.assertEqual(e["causal_status"], {"grade": "reliable", "reasons": []})


class CausalLanguage(unittest.TestCase):
    def test_banned_pattern(self):
        for w in ("caused", "causes", "drove", "drives", "driven", "proved", "proves", "proven"):
            self.assertTrue(BANNED_CAUSAL.search(f"the edit {w} the lift"), w)
        for w in ("approved", "improves", "because", "driver_id", "delivery"):
            self.assertFalse(BANNED_CAUSAL.search(f"the {w} text"), w)

    def test_no_causal_verbs_in_any_non_reliable_finding(self):
        fixtures = [ab(method=(VERIFIED, CONTAMINATED)),
                    ab(changed=("This is the Brand control in Boston. " + CONFOUNDED, TREAT)),
                    ab(changed=(UNVERIFIED, UNVERIFIED)), ab(spend=(50.0, 60.0))]
        f = ab()
        f.rows["secondary_reports"][-1].update(numerator=None, settles_on="2026-06-20")
        fixtures.append(f)
        for fx in fixtures:
            x = one(fx)
            self.assertNotEqual(x.claim_level, "single_element_credit")
            self.assertIsNone(BANNED_CAUSAL.search(x.finding), x.finding)


class ValidatorIsIndependent(unittest.TestCase):
    def tamper(self, f, fn):
        ds, cc, cs, _ = run(f)
        x = fn(cs.analyses[0])
        return validate_case_comparisons(ds, cc, dataclasses.replace(cs, analyses=(x,)))

    def test_causal_verb_in_confounded_finding_detected(self):
        rep = self.tamper(ab(changed=("This is the Brand control in Boston. " + CONFOUNDED, TREAT)),
                          lambda x: dataclasses.replace(x, finding=x.finding + " The new still drove the lift."))
        self.assertTrue(any("causal verb" in e for e in rep.errors))

    def test_raised_claim_level_detected(self):
        rep = self.tamper(ab(spend=(50.0, 60.0)), lambda x: dataclasses.replace(x, claim_level="single_element_credit"))
        self.assertTrue(any("claim level" in e for e in rep.errors))

    def test_changed_grade_detected(self):
        rep = self.tamper(ab(changed=(UNVERIFIED, UNVERIFIED)), lambda x: dataclasses.replace(x, grade="reliable"))
        self.assertTrue(any("P1.2 grade" in e for e in rep.errors))

    def test_wrong_lift_detected(self):
        def bad(x):
            d = [dataclasses.replace(m, exact=Fraction(40), reported=Decimal("40.00"))
                 if m.name == "outcome_lift_pct" else m for m in x.differences]
            return dataclasses.replace(x, differences=tuple(d))
        self.assertTrue(any(": outcome_lift_pct" in e for e in self.tamper(ab(), bad).errors))

    def test_missing_reference_detected(self):
        rep = self.tamper(ab(), lambda x: dataclasses.replace(
            x, evidence=tuple(r for r in x.evidence if r.table != "secondary_reports")))
        self.assertTrue(any("not cited" in e for e in rep.errors))

    def test_swapped_roles_detected(self):
        rep = self.tamper(ab(), lambda x: dataclasses.replace(
            x, arms=tuple(dataclasses.replace(a, role="treatment" if a.role == "control" else "control")
                          for a in x.arms)))
        self.assertTrue(any("role" in e for e in rep.errors))



DEFER = ("The planned comparison changed the presentation. The traffic handoff also reports a CTA difference. "
         "Use the ad catalog and the delivery playback window to verify the treatment.")


def seg(f, sid, did, start, end, rep="2026-06-01"):
    f.rows["video_segment_metrics"].append(dict(segment_report_id=sid, delivery_id=did, segment_start_ms=start,
                                                segment_end_ms=end, playbacks_at_start=10, playbacks_at_end=5,
                                                cta_clicks=1, reported_on=rep))
    return f


def deferring(ctas=("Learn More", "Install Now"), windows=((0, 3900), (0, 10005)), media=("a.mp4", "a.mp4")):
    f = ab(changed=(DEFER, DEFER))
    for i, row in enumerate(f.rows["ads"][:2]):
        row.update(cta=ctas[i], media_path=f"media/x/{media[i]}")
    for i, w in enumerate(windows):
        if w:
            seg(f, f"seg{i + 1}", f"d{i + 1}", *w)
    return f


class Revision(unittest.TestCase):
    """P2.2 review revisions: advantage, per-delivery reporting, catalog differences, held fixed, money, contract."""

    def test_reference_arm_leads_lift_and_advantage_kept_apart(self):
        x = one(ab(q=(18, 12)))                                         # the control leads (case_32 shape)
        lift, adv = x.difference("outcome_lift_pct"), x.difference("leading_arm_outcome_advantage_pct")
        self.assertEqual((lift.exact, lift.reported), (Fraction(-100, 3), Decimal("-33.33")))   # sign kept
        self.assertEqual((adv.exact, adv.reported, x.leading_arm), (Fraction(50), Decimal("50.00"), "arm_01"))
        self.assertIn("The control (arm_01) had 50% more qualifying outcomes than the treatment (arm_02), as tested "
                      "(18 versus 12).", x.finding)
        self.assertIn("Measured as the treatment (arm_02) against the control (arm_01), the observed lift is -33.33%.",
                      x.finding)

    def test_other_arm_leads_advantage_equals_lift(self):
        x = one(ab(q=(10, 15)))
        self.assertEqual(x.leading_arm, "arm_02")
        self.assertEqual(x.difference("leading_arm_outcome_advantage_pct").exact,
                         x.difference("outcome_lift_pct").exact)
        self.assertNotIn("observed lift is", x.finding)

    def test_tie_unequal_spend_and_zero_trailing(self):
        x = one(ab(q=(12, 12)))
        self.assertEqual((x.leading_arm, x.difference("leading_arm_outcome_advantage_pct").exact), (None, 0))
        self.assertIn("Both arms had 12 qualifying outcomes, as tested.", x.finding)
        y = one(ab(spend=(50.0, 60.0)))
        a = y.difference("leading_arm_outcome_advantage_pct")
        self.assertEqual((a.status, a.reason, y.leading_arm),
                         (MetricStatus.NOT_APPLICABLE, "unequal_spend_advantage_suppressed", None))
        self.assertNotIn("more qualifying outcomes", y.finding)
        z = one(ab(q=(6, 0)))
        self.assertEqual((z.leading_arm, z.difference("leading_arm_outcome_advantage_pct").reason),
                         ("arm_01", "zero_outcomes_in_trailing_arm"))

    def test_unverified_pooling_keeps_incomplete_level_and_reports_each_delivery(self):
        f = ArmsAndPooling().pooled(VERIFIED)
        f.rows["outcome_reports"][-1].update(count=None, settles_on="2026-06-20")   # d3 pending: incomplete
        x = one(f)
        self.assertEqual((x.grade, x.claim_level), ("incomplete", "settled_parts_only"))
        self.assertIn("arm_not_combinable", x.claim_modifiers)
        self.assertEqual(x.differences, ())
        a2 = x.arm("arm_02")
        self.assertEqual([d.meets_limit for d in a2.deliveries], [True, True])
        for t in ("because pooling of its deliveries is not verified by the assignment record",
                  "d2 spent $50.00 for 15 qualifying outcomes ($3.33 each), and its m was 2% (1/50), which met the "
                  "10% limit", "d3 spent $0.00 with qualifying outcomes pending until 2026-06-20, after the decision "
                  "deadline, and its m was 0% (0/20), which met the 10% limit"):
            self.assertIn(t, x.finding)

    def test_uncombined_arm_caps_a_higher_grade_at_descriptive(self):
        x = one(ArmsAndPooling().pooled(VERIFIED))
        self.assertEqual((x.grade, x.claim_level, x.claim_modifiers),
                         ("assignment_unverified", "descriptive_only", ("arm_not_combinable",)))   # not raw numbers
        self.assertIn("Assignment or pooling is not verified by a recorded audit", x.finding)

    def test_catalog_replaces_generic_items_and_keeps_grade(self):
        f = deferring()
        ds, cc, cs, _ = run(f)
        x = cs.analyses[0]
        p12 = next(e for e in cc.experiments if e.comparison_id == "ab1")
        self.assertEqual(x.grade, p12.causal_status)
        self.assertEqual(x.varied, ("CTA label (Learn More versus Install Now)",
                                    "played window (0 s to 3.9 s versus 0 s to 10.005 s)"))
        self.assertNotIn("presentation (not verified)", x.varied)
        self.assertTrue(any("read from the ad catalog" in lim for lim in x.limitations))

    def test_catalog_media_and_no_difference(self):
        x = one(deferring(ctas=("Shop Now", "Shop Now"), windows=(None, None), media=("a.jpg", "b.jpg")))
        self.assertIn("media file (a.jpg versus b.jpg)", x.varied)
        self.assertIn(_HANDOFF, x.varied)                     # catalog labels match: the handoff item stays
        self.assertTrue(any("CTA labels match" in lim for lim in x.limitations))

    def test_segment_after_cutoff_excluded_from_window(self):
        f = seg(deferring(), "late", "d1", 0, 30000, rep="2026-06-10")
        x = one(f)
        self.assertEqual(next(c for c in x.catalog if c.arm_id == "arm_01").played_window_ms, (0, 3900))
        self.assertNotIn("late", {r.source_id for r in x.evidence})

    def test_held_fixed_compound_split_only_when_known(self):
        x = one(ab(held="Both arms shared platform and placement, offer and CTA, red and blue, and total arm spend."))
        self.assertEqual(x.held_fixed, ("platform", "placement", "offer", "CTA", "red and blue", "spend"))

    def test_money_has_two_decimals(self):
        x = one(ab(spend=(50.5, 50.5)))
        self.assertIn("spent $50.50 for 10 qualifying outcomes ($5.05 each)", x.finding)
        import re as _re
        self.assertTrue(all(_re.fullmatch(r"\$\d+\.\d\d", m) for m in _re.findall(r"\$[\d.]+", x.finding)))

    def test_contract_is_json_native_and_exact(self):
        import json
        from campaign_agent.report.comparisons import json_number
        f = ArmsAndPooling().pooled(VERIFIED)
        e = comparison_contract_entry(one(f))
        back = json.loads(json.dumps(e), parse_float=Decimal)
        a2 = back["arm_results"][1]
        self.assertEqual((a2["combined"], a2["spend_usd"]), (False, None))
        self.assertEqual([d["delivery_id"] for d in a2["deliveries"]], ["d2", "d3"])
        self.assertEqual(back["arm_results"][0]["cost_per_outcome_usd"]["value"], Decimal("5"))
        self.assertEqual(json_number(Decimal("3.33")), 3.33)
        with self.assertRaises(ValueError):
            json_number(Decimal("0.1000000000000000055511151231257827"))


_HANDOFF = "CTA label (reported by the traffic handoff)"


class ValidatorCatchesRevisionDefects(unittest.TestCase):
    def tamper(self, f, fn):
        ds, cc, cs, _ = run(f)
        return validate_case_comparisons(ds, cc, dataclasses.replace(cs, analyses=(fn(cs.analyses[0]),))).errors

    def test_missing_rate_in_finding(self):
        errs = self.tamper(ab(), lambda x: dataclasses.replace(x, finding=x.finding.replace("(1/50)", "")))
        self.assertTrue(any("finding omits" in e for e in errs))

    def test_wrong_leader(self):
        errs = self.tamper(ab(q=(18, 12)), lambda x: dataclasses.replace(x, leading_arm="arm_02"))
        self.assertTrue(any("leading arm" in e for e in errs))

    def test_advantage_sentence_names_wrong_arm(self):
        errs = self.tamper(ab(q=(18, 12)), lambda x: dataclasses.replace(
            x, finding=x.finding.replace("The control (arm_01) had 50%", "The treatment (arm_02) had 50%")))
        self.assertTrue(any("wrong leader" in e for e in errs))

    def test_one_decimal_money(self):
        errs = self.tamper(ab(), lambda x: dataclasses.replace(x, finding=x.finding + " Spend was $50.5."))
        self.assertTrue(any("two decimals" in e for e in errs))

    def test_generic_presentation_kept(self):
        errs = self.tamper(deferring(), lambda x: dataclasses.replace(x, varied=(_HANDOFF, "presentation (not verified)")))
        self.assertTrue(any("generic presentation" in e for e in errs))

    def test_catalog_fact_altered(self):
        errs = self.tamper(deferring(), lambda x: dataclasses.replace(
            x, catalog=tuple(dataclasses.replace(c, played_window_ms=(0, 1)) for c in x.catalog)))
        self.assertTrue(any("played window" in e for e in errs))

    def test_invented_and_dropped_held_fixed(self):
        errs = self.tamper(ab(), lambda x: dataclasses.replace(x, held_fixed=x.held_fixed[:5] + ("weather",)))
        self.assertTrue(any("'weather' not in the record" in e for e in errs))
        self.assertTrue(any("delivery dates dropped" in e for e in errs))

    def test_wrong_delivery_cpo_and_net_value(self):
        def bad_cpo(x):
            a = x.arms[0]
            d = dataclasses.replace(a.deliveries[0], cost_per_outcome=dataclasses.replace(
                a.deliveries[0].cost_per_outcome, exact=Fraction(1)))
            return dataclasses.replace(x, arms=(dataclasses.replace(a, deliveries=(d,)),) + x.arms[1:])
        self.assertTrue(any("CPO exact" in e for e in self.tamper(ab(), bad_cpo)))

        def bad_net(x):
            a = x.arms[0]
            return dataclasses.replace(x, arms=(dataclasses.replace(a, primary=dataclasses.replace(
                a.primary, exact=Fraction(1))),) + x.arms[1:])
        self.assertTrue(any("net value" in e for e in self.tamper(ab(objective="net_value", outcome_value_usd="10"),
                                                                    bad_net)))

    def test_pending_date_removed(self):
        f = ab()
        f.rows["secondary_reports"][-1].update(numerator=None, settles_on="2026-06-20")
        errs = self.tamper(f, lambda x: dataclasses.replace(x, finding=x.finding.replace("2026-06-20", "later")))
        self.assertTrue(any("pending date" in e for e in errs))

    def test_lowered_incomplete_level_detected(self):
        f = ArmsAndPooling().pooled(VERIFIED)
        f.rows["outcome_reports"][-1].update(count=None, settles_on="2026-06-20")
        errs = self.tamper(f, lambda x: dataclasses.replace(x, claim_level="raw_numbers_only"))
        self.assertTrue(any("claim level" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
