"""P1.2 constraint intelligence: synthetic unit tests and adversarial combinations (no real data)."""
import os
import sys
import unittest
from decimal import Decimal
from fractions import Fraction

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from campaign_agent.allocation.constraints import Certainty, Outcome, Verdict, evaluate  # noqa: E402
from campaign_agent.allocation.experiments import assess_comparisons  # noqa: E402
from campaign_agent.allocation.rules import classify_limit_reason, parse_question, word_int  # noqa: E402
from campaign_agent.dataset import Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402
from tests.test_candidates import Fx  # noqa: E402

VERIFIED = ("Eligibility was established before randomization. Subjects were assigned to mutually exclusive arms "
            "from one roster.")
CONTAMINATED = "Refill delivery under the treatment label after the roster closed."


class CFx(Fx):
    """Fx plus question text, limit reasons and A/B text, evaluated through P1.2."""

    def q(self, text):
        self.req["question"] = text
        return self

    def set(self, **kw):
        self.req.update(kw)
        return self

    def limit(self, lid, sid, aid, spend, eff="2026-06-01", rep="2026-06-01", capacity=None, reason="r"):
        super().limit(lid, sid, aid, spend, eff, rep, capacity)
        self.rows["ad_limits"][-1]["reason"] = reason
        return self

    def arm(self, cid, arm, did, rep="2026-06-01", method=VERIFIED, changed="The attachment changed."):
        super().arm(cid, arm, did, rep)
        self.rows["ab_tests"][-1].update(assignment_method=method, changed_element=changed)
        return self

    def good(self, aid, sid, spend=10.0, outcomes=5, num=0, den=50, did=None):
        did = did or f"d_{aid}_{sid}"
        return self.delivery(did, sid, aid, spend=spend).outcome(did, outcomes).secondary(did, num, den)

    def run(self):
        ds = Dataset.from_rows(self.rows, [self.req])
        self.ev = build_case_evidence(ds, "c1")
        return evaluate(ds, self.ev)


def res(cc, cid, constraint):
    return [r for r in cc.decision(cid).results if r.constraint == constraint]


def reason(cc, cid, constraint):
    rs = res(cc, cid, constraint)
    return rs[0].reason if rs else None


def base(n_ads=2, scope_cap=None):
    f = CFx().scope("scope_1", cap=scope_cap)
    for i in range(1, n_ads + 1):
        f.ad(f"ad_{i}").good(f"ad_{i}", "scope_1")
    return f


# ---------------------------------------------------------------- rules.py

class RuleParsing(unittest.TestCase):
    def test_numbers_and_ids_extracted(self):
        qp = parse_question("The shared cap covers ad_135 and ad_136 together. The shared cap published and "
                            "effective on 2026-09-29 was $133. Require at least 9 confirmed outcomes before funding "
                            "an unproven option.")
        self.assertEqual(qp.of("shared_cap_members")[0].get("ad_b"), "ad_136")
        self.assertEqual(qp.of("shared_cap_value")[0].get("amount"), "133")
        self.assertEqual(qp.of("min_confirmed_outcomes")[0].get("n"), "9")
        self.assertEqual(qp.ambiguities, ())

    def test_unknown_restriction_is_ambiguity_with_ids_not_a_rule(self):
        qp = parse_question("The Florida stock note limits ad_7 to one market.")
        self.assertEqual(qp.rules, ())
        self.assertEqual(len(qp.ambiguities), 1)
        self.assertIn("ad_7", qp.ambiguities[0].referenced_ids)

    def test_plain_question_creates_no_rules(self):
        qp = parse_question("Which ad should receive the next $50?")
        self.assertFalse(qp.of("min_confirmed_outcomes"))
        self.assertEqual(qp.ambiguities, ())

    def test_limit_families(self):
        self.assertEqual(classify_limit_reason("Signed indivisible booking for the next flight: $150 total."),
                         ("indivisible_block", ("150",)))
        self.assertEqual(classify_limit_reason("Signed account finance terms for this full $90 booking. "
                                               "Contribution is $9.20 per qualifying order.")[1], ("90", "9.20"))
        self.assertEqual(classify_limit_reason("Provisional quote pending legal.")[0], "provisional")
        self.assertEqual(classify_limit_reason("Placement cap for the flight.")[0], "plain")
        self.assertEqual(word_int("two"), 2)

    def test_test_slot_quotes_are_not_creative_requirements(self):
        slot = ("Signed placement clearance for the current rollout. The separate New York test slot is January 28. "
                "Each arm must book 15 distinct eligible recipients.")
        pdf = ("Both slots attach to this general PDF version and share the same US population rules. Standard "
               "costs $28 total, needs 24 assigned users per arm.")
        self.assertEqual(classify_limit_reason(slot)[0], "test_slot_terms")
        self.assertEqual(classify_limit_reason(pdf)[0], "test_slot_terms")
        # narrow scope: the plain clearance sentence and real creative conditions are unchanged
        self.assertEqual(classify_limit_reason("Signed placement clearance for the current rollout.")[0], "plain")
        self.assertEqual(classify_limit_reason("Signed placement clearance for the current rollout. The render must "
                                               "show the logo.")[0], "creative_requirement")
        self.assertEqual(classify_limit_reason("Cross-check this unit against the same placement sign-off. The "
                                               "artwork must show the trim.")[0], "creative_requirement")


# ---------------------------------------------------------------- single constraints

class DataConstraints(unittest.TestCase):
    def test_clean_candidate_eligible_with_structured_results(self):
        cc = base(1).run()
        d = cc.decision("ad_1@scope_1")
        self.assertEqual(d.verdict, Verdict.ELIGIBLE)
        self.assertIsNone(d.primary_reason)
        for r in d.results:
            self.assertIsInstance(r.outcome, Outcome)
            self.assertIsInstance(r.certainty, Certainty)
            self.assertTrue(r.reason)
        self.assertEqual(reason(cc, "ad_1@scope_1", "scope_cap"), "uncapped_scope")

    def test_zero_scope_cap_rejects_but_missing_cap_does_not(self):
        cc = base(1, scope_cap=0).run()
        self.assertEqual(cc.decision("ad_1@scope_1").primary_reason, "scope_cap_zero")
        self.assertNotIn("scope:scope_1", [c.cap_id for c in base(1).run().caps])

    def test_blocked_ad_limit_rejects(self):
        cc = base(1).limit("l1", "scope_1", "ad_1", 0).run()
        self.assertEqual(cc.decision("ad_1@scope_1").primary_reason, "ad_limit_blocked")

    def test_future_limit_is_scheduled_not_in_force(self):
        cc = base(1).limit("l1", "scope_1", "ad_1", 0, eff="2026-06-20").run()
        self.assertEqual(reason(cc, "ad_1@scope_1", "ad_limit"), "no_limit_in_force")
        self.assertEqual(cc.decision("ad_1@scope_1").verdict, Verdict.ELIGIBLE)

    def test_limit_text_contradicting_dates_holds(self):
        cc = base(1).limit("l1", "scope_1", "ad_1", 40, reason="Provisional quote only.").run()
        d = cc.decision("ad_1@scope_1")
        self.assertEqual((d.verdict, d.primary_reason), (Verdict.HELD, "limit_text_conflicts_with_dates"))

    def test_test_slot_quote_limit_is_a_plain_cap_not_a_hold(self):
        reason = ("Signed placement clearance for the current rollout. The separate New York test slot is January 28. "
                  "The agreed media floor is $22 for each arm. Each arm must book 15 distinct eligible recipients.")
        cc = base(2).limit("l1", "scope_1", "ad_1", 47, reason=reason).run()
        d = cc.decision("ad_1@scope_1")
        self.assertEqual(d.verdict, Verdict.ELIGIBLE)
        self.assertEqual(res(cc, "ad_1@scope_1", "test_slot_terms")[0].reason, "test_slot_terms_recorded")
        self.assertIn("ad_limit:ad_1@scope_1", [k.cap_id for k in cc.caps])
        self.assertEqual([k.amount_usd for k in cc.caps if k.cap_id == "ad_limit:ad_1@scope_1"], [Decimal("47")])

    def test_creative_requirement_limit_holds_with_reason(self):
        cc = base(2).limit("l1", "scope_1", "ad_1", 40, reason="The render must keep the logo visible.").run()
        self.assertEqual(cc.decision("ad_1@scope_1").primary_reason, "creative_inspection_required")
        self.assertEqual(cc.decision("ad_2@scope_1").verdict, Verdict.ELIGIBLE)

    def test_secondary_boundary_inclusive_and_floor(self):
        cc = CFx().scope("scope_1").ad("ad_1").good("ad_1", "scope_1", num=5, den=50).run()      # 10% <= 10
        self.assertEqual(reason(cc, "ad_1@scope_1", "secondary_threshold"), "secondary_meets_limit")
        cc = CFx().scope("scope_1").ad("ad_1").good("ad_1", "scope_1", num=501, den=5000).run()  # 10.02%
        self.assertEqual(reason(cc, "ad_1@scope_1", "secondary_threshold"), "secondary_exceeds_limit")
        cc = CFx().set(secondary_operator=">=", secondary_limit_pct="88").scope("scope_1").ad("ad_1") \
            .good("ad_1", "scope_1", num=87, den=100).run()
        self.assertEqual(reason(cc, "ad_1@scope_1", "secondary_threshold"), "secondary_below_floor")

    def test_pending_outcome_rejects_and_says_when_it_could_change(self):
        f = CFx().scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1") \
            .outcome("d1", None, settles="2026-06-09").secondary("d1", 0, 10)
        r = res(f.run(), "ad_1@scope_1", "primary_evidence")[0]
        self.assertEqual(r.reason, "outcome_pending")
        self.assertIn("2026-06-09", r.can_change)
        self.assertIn("after the decision deadline", r.detail)

    def test_missing_value_terms_holds_net_value_candidate(self):
        cc = base(1).set(objective="net_value").run()
        self.assertEqual(cc.decision("ad_1@scope_1").primary_reason, "value_terms_missing")

    def test_request_outcome_value_minus_incentive(self):
        cc = base(1).set(objective="net_value", outcome_value_usd="12.5", incentive_cost_usd="0.55").run()
        vt = cc.value_terms[0]
        self.assertEqual(vt.net_per_outcome_usd, Decimal("11.95"))


class TextConstraints(unittest.TestCase):
    def test_min_confirmed_outcomes_exact_boundary(self):
        f = CFx().q("Require at least 5 confirmed outcomes before funding an unproven option.").scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1", outcomes=5).ad("ad_2").good("ad_2", "scope_1", outcomes=4)
        cc = f.run()
        self.assertEqual(cc.decision("ad_1@scope_1").verdict, Verdict.ELIGIBLE)
        self.assertEqual(cc.decision("ad_2@scope_1").primary_reason, "below_min_confirmed_outcomes")

    def test_shared_cap_latest_in_force_value_only(self):
        f = base(3).q("The shared cap covers ad_1 and ad_2 together. The shared cap published and effective on "
                      "2026-05-01 was $80. The shared cap published and effective on 2026-06-01 is $60. The shared "
                      "cap published and effective on 2026-06-20 will be $200.")
        cc = f.run()
        shared = [c for c in cc.caps if c.kind == "shared"]
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0].amount_usd, Decimal("60"))
        self.assertEqual(shared[0].members, ("ad_1@scope_1", "ad_2@scope_1"))
        self.assertIsNone(reason(cc, "ad_3@scope_1", "shared_cap"))

    def test_creative_prerequisite_question_holds_all(self):
        cc = base(2).q("Placement approval requires the shipped creative to use summer close-up.").run()
        for d in cc.decisions:
            self.assertEqual((d.verdict, d.primary_reason), (Verdict.HELD, "creative_inspection_required"))

    def test_audited_floor_conflicting_with_request_holds(self):
        cc = CFx().set(secondary_operator=">=", secondary_limit_pct="90").q("The audited rate must be at least 88%.") \
            .scope("scope_1").ad("ad_1").good("ad_1", "scope_1", num=95, den=100).run()
        self.assertEqual(cc.decision("ad_1@scope_1").primary_reason, "text_floor_conflicts_with_request")

    def test_unparsed_sentence_naming_ad_holds_only_that_ad(self):
        cc = base(2).q("The Florida stock note limits ad_1 to one market.").run()
        self.assertEqual(cc.decision("ad_1@scope_1").primary_reason, "unparsed_restriction")
        self.assertEqual(cc.decision("ad_2@scope_1").verdict, Verdict.ELIGIBLE)

    def test_unparsed_sentence_without_ids_is_case_note_only(self):
        cc = base(2).q("The archive includes masters with shared footage.").run()
        self.assertTrue(all(d.verdict is Verdict.ELIGIBLE for d in cc.decisions))
        self.assertIn("unparsed_restriction_unattributed", [r.reason for r in cc.case_results])

    def test_followup_condition_requires_settled_zero(self):
        q = "Account note: Recommend a follow-up creative test for ad_1 only if the current cohort has a settled count of zero."
        f = CFx().q(q).scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", 0) \
            .secondary("d1", 0, 9)
        self.assertIn("followup_condition_met", [r.reason for r in f.run().case_results])
        f = CFx().q(q).scope("scope_1").ad("ad_1").delivery("d1", "scope_1", "ad_1") \
            .outcome("d1", None, settles="2026-06-09").secondary("d1", 0, 9)
        self.assertIn("followup_condition_not_met", [r.reason for r in f.run().case_results])


class Experiments(unittest.TestCase):
    def _cmp(self, method_a=VERIFIED, method_b=VERIFIED, changed_b="The attachment changed."):
        f = CFx().scope("scope_1").ad("ad_1").ad("ad_2")
        f.good("ad_1", "scope_1", did="d1").good("ad_2", "scope_1", did="d2")
        f.arm("ab_1", "arm_01", "d1", method=method_a, changed="The original image.")
        f.arm("ab_1", "arm_02", "d2", method=method_b, changed=changed_b)
        return f.run()

    def test_verified_single_change_is_reliable(self):
        self.assertEqual(self._cmp().experiments[0].causal_status, "reliable")

    def test_unverified_assignment_never_gets_causal_credit(self):
        a = self._cmp(method_b="Arms were filled from whoever opened the app.").experiments[0]
        self.assertEqual(a.causal_status, "assignment_unverified")
        self.assertFalse(a.causal_credit_allowed)

    def test_contaminated_but_historical_performance_still_usable(self):
        cc = self._cmp(method_b=CONTAMINATED)
        self.assertEqual(cc.experiments[0].causal_status, "contaminated")
        for d in cc.decisions:          # requirement 10: independent history is not blocked
            self.assertEqual(d.verdict, Verdict.ELIGIBLE)
            self.assertEqual(res(cc, d.candidate_id, "experiment_evidence")[0].outcome, Outcome.INFO)

    def test_extra_reported_difference_confounds(self):
        a = self._cmp(changed_b="The attachment changed. The handoff also reports a CTA difference.").experiments[0]
        self.assertEqual(a.causal_status, "confounded")


# ---------------------------------------------------------------- adversarial combinations

class AdversarialCombinations(unittest.TestCase):
    def test_zero_outcomes_with_passing_secondary_case55_shape(self):
        """A settled zero rejects on the primary metric; the measured secondary stays an independent PASS."""
        f = CFx().q("Account note: Recommend a follow-up creative test for ad_1 only if the current cohort has a "
                    "settled count of zero.").set(secondary_limit_pct="8").scope("scope_1", cap=120)
        f.ad("ad_1").delivery("d1", "scope_1", "ad_1", spend=60.0).outcome("d1", None, rep="2026-05-20",
                                                                           settles="2026-06-05")
        f.outcome("d1", 0, rep="2026-06-05").secondary("d1", 40, 725)
        f.ad("ad_2").good("ad_2", "scope_1", outcomes=60).limit("l2", "scope_1", "ad_2", 60)
        cc = f.run()
        d1 = cc.decision("ad_1@scope_1")
        self.assertEqual((d1.verdict, d1.primary_reason), (Verdict.REJECTED, "outcome_measured_zero"))
        sec = res(cc, "ad_1@scope_1", "secondary_threshold")[0]
        self.assertEqual((sec.outcome, sec.reason), (Outcome.PASS, "secondary_meets_limit"))
        self.assertIn(("rate_pct", "160/29"), sec.values)          # 40/725 = 5.517% exactly
        self.assertEqual(d1.reasons, ("outcome_measured_zero",))
        self.assertEqual(cc.decision("ad_2@scope_1").verdict, Verdict.ELIGIBLE)
        self.assertIn("followup_condition_met", [r.reason for r in cc.case_results])

    def test_shared_cap_plus_blocked_limit_plus_pending_secondary(self):
        f = CFx().q("The shared cap covers ad_1 and ad_2 together. The shared cap published and effective on "
                    "2026-06-01 is $70.").scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1").limit("l1", "scope_1", "ad_1", 0)
        f.ad("ad_2").delivery("d2", "scope_1", "ad_2").outcome("d2", 9).secondary("d2", None, 40,
                                                                                    settles="2026-06-10")
        f.ad("ad_3").good("ad_3", "scope_1")
        cc = f.run()
        d1, d2 = cc.decision("ad_1@scope_1"), cc.decision("ad_2@scope_1")
        self.assertEqual(d1.primary_reason, "ad_limit_blocked")
        self.assertEqual(d2.primary_reason, "secondary_pending")
        self.assertEqual(reason(cc, "ad_1@scope_1", "shared_cap"), "shared_cap_member")
        self.assertEqual(cc.decision("ad_3@scope_1").verdict, Verdict.ELIGIBLE)
        self.assertEqual([c.amount_usd for c in cc.caps if c.kind == "shared"], [Decimal("70")])

    def test_every_failure_is_preserved_not_only_the_first(self):
        f = CFx().q("Require at least 10 confirmed outcomes before funding an unproven option.").scope("scope_1", cap=0)
        f.ad("ad_1").good("ad_1", "scope_1", outcomes=3, num=9, den=50).limit("l1", "scope_1", "ad_1", 0)
        d = f.run().decision("ad_1@scope_1")
        self.assertEqual(d.verdict, Verdict.REJECTED)
        self.assertEqual(set(d.reasons), {"scope_cap_zero", "ad_limit_blocked", "secondary_exceeds_limit",
                                          "below_min_confirmed_outcomes"})

    def test_fail_dominates_hold(self):
        f = CFx().q("The stock note limits ad_1 to one market.").scope("scope_1").ad("ad_1") \
            .good("ad_1", "scope_1", num=9, den=50)
        d = f.run().decision("ad_1@scope_1")
        self.assertEqual(d.verdict, Verdict.REJECTED)
        self.assertEqual(d.reasons, ("secondary_exceeds_limit", "unparsed_restriction"))

    def test_min_outcomes_with_pending_count_never_counts_pending(self):
        f = CFx().q("Require at least 1 confirmed outcomes before funding an unproven option.").scope("scope_1")
        f.ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", None, settles="2026-06-06") \
            .secondary("d1", 0, 9)
        cc = f.run()
        self.assertEqual(reason(cc, "ad_1@scope_1", "min_confirmed_outcomes"), "below_min_confirmed_outcomes")

    def test_worst_case_bound_only_for_matching_pending_candidate(self):
        q = ("It covers a fixed 100-checkout cohort: 98 have been adjudicated and two are unresolved. The reconciler "
             "confirmed that each unresolved checkout can add at most one misroute and that the denominator stays "
             "100. The audit handoff records 0 misroutes among the 98 adjudicated checkouts. Require the Spanish "
             "variant’s worst-case rate to be at or below the 2% limit before spending today.")
        f = CFx().q(q).set(secondary_limit_pct="2").scope("scope_1")
        f.ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", 7).secondary("d1", None, 100,
                                                                                    settles="2026-06-09")
        f.ad("ad_2").delivery("d2", "scope_1", "ad_2").outcome("d2", 7).secondary("d2", None, 60,
                                                                                    settles="2026-06-09")
        cc = f.run()
        r1 = res(cc, "ad_1@scope_1", "secondary_threshold")[0]
        self.assertEqual((r1.outcome, r1.reason), (Outcome.PASS, "secondary_worst_case_within_limit"))
        self.assertIn(("worst_pct", "2"), r1.values)
        self.assertIn(("tolerable_additional", "2"), r1.values)
        self.assertEqual(reason(cc, "ad_2@scope_1", "secondary_threshold"), "secondary_pending")

    def test_worst_case_exceeding_limit_fails(self):
        q = ("It covers a fixed 100-checkout cohort: 97 have been adjudicated and three are unresolved. The "
             "reconciler confirmed that each unresolved checkout can add at most one misroute and that the "
             "denominator stays 100. The audit handoff records 0 misroutes among the 97 adjudicated checkouts. "
             "Require the Spanish variant’s worst-case rate to be at or below the 2% limit before spending today.")
        f = CFx().q(q).set(secondary_limit_pct="2").scope("scope_1")
        f.ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", 7).secondary("d1", None, 100,
                                                                                    settles="2026-06-09")
        self.assertEqual(f.run().decision("ad_1@scope_1").primary_reason, "secondary_worst_case_exceeds_limit")

    def test_worst_case_with_inconsistent_numbers_does_not_relax(self):
        q = ("It covers a fixed 100-checkout cohort: 98 have been adjudicated and two are unresolved. The reconciler "
             "confirmed that each unresolved checkout can add at most one misroute and that the denominator stays "
             "120. The audit handoff records 0 misroutes among the 98 adjudicated checkouts. Require the Spanish "
             "variant’s worst-case rate to be at or below the 2% limit before spending today.")
        f = CFx().q(q).set(secondary_limit_pct="2").scope("scope_1")
        f.ad("ad_1").delivery("d1", "scope_1", "ad_1").outcome("d1", 7).secondary("d1", None, 100,
                                                                                    settles="2026-06-09")
        cc = f.run()
        self.assertEqual(cc.decision("ad_1@scope_1").primary_reason, "secondary_pending")
        self.assertIn("worst_case_inconsistent", [r.reason for r in cc.case_results])

    def test_dual_gate_both_metrics_must_pass(self):
        q = ("Require a clean live-mode audit and a first-attempt routing audit that passes the floor. Require zero "
             "live-mode misroutes in the separate live-mode routing review.")
        f = CFx().q(q).set(secondary_operator=">=", secondary_limit_pct="95").scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1", num=96, den=100, did="d1").secondary("d1", 0, 300,
                                                                                metric="live_mode_misrouting_rate")
        f.ad("ad_2").good("ad_2", "scope_1", num=99, den=100, did="d2").secondary("d2", 1, 300,
                                                                                metric="live_mode_misrouting_rate")
        f.ad("ad_3").good("ad_3", "scope_1", num=90, den=100, did="d3").secondary("d3", 0, 300,
                                                                                metric="live_mode_misrouting_rate")
        cc = f.run()
        self.assertEqual(cc.decision("ad_1@scope_1").verdict, Verdict.ELIGIBLE)
        self.assertEqual(cc.decision("ad_2@scope_1").primary_reason, "second_metric_nonzero")
        self.assertEqual(cc.decision("ad_3@scope_1").primary_reason, "secondary_below_floor")

    def test_dual_gate_unknown_metric_holds_rather_than_passes(self):
        q = "Require zero live-mode misroutes in the separate live-mode routing review."
        f = CFx().q(q).scope("scope_1").ad("ad_1").good("ad_1", "scope_1", did="d1") \
            .secondary("d1", 0, 300, metric="checkout_error_rate")
        self.assertEqual(f.run().decision("ad_1@scope_1").primary_reason, "second_metric_not_identified")

    def test_creative_hold_plus_independent_candidate_in_other_scope(self):
        f = CFx().scope("scope_1").scope("scope_2").ad("ad_1").ad("ad_2")
        f.good("ad_1", "scope_1").limit("l1", "scope_1", "ad_1", 50, reason="Do not ship the motion cut.")
        f.good("ad_2", "scope_2")
        cc = f.run()
        self.assertEqual(cc.decision("ad_1@scope_1").verdict, Verdict.HELD)
        self.assertEqual(cc.decision("ad_2@scope_2").verdict, Verdict.ELIGIBLE)

    def test_block_structure_from_signed_limits_and_price_mismatch_holds(self):
        f = CFx().q("Book at most one complete block at its signed amount. No partial blocks.").scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1").limit(
            "l1", "scope_1", "ad_1", 150, reason="Signed indivisible booking for the next flight: $150 total.")
        f.ad("ad_2").good("ad_2", "scope_1").limit(
            "l2", "scope_1", "ad_2", 70, reason="Signed indivisible booking for the next flight: $71 total.")
        cc = f.run()
        st = cc.structures[0]
        self.assertEqual((st.kind, st.at_most, st.source), ("indivisible_blocks", 1, "question+limits"))
        self.assertEqual([(o.candidate_id, o.price_usd) for o in st.options], [("ad_1@scope_1", Decimal("150"))])
        self.assertEqual(cc.decision("ad_2@scope_1").primary_reason, "booking_price_mismatch")

    def test_block_rule_without_signed_blocks_holds_everything(self):
        cc = base(2).q("Book at most one complete block at its signed amount.").run()
        self.assertTrue(all(d.primary_reason == "block_rule_without_signed_blocks" for d in cc.decisions))

    def test_alternatives_with_finance_terms_and_negative_net_carry_through(self):
        q = ("The reservations are full-budget alternatives. Use at most one and leave the budget unallocated if "
             "neither offers positive net value.")
        f = CFx().q(q).set(objective="net_value", incentive_cost_usd="9.50").scope("scope_1")
        f.ad("ad_1").good("ad_1", "scope_1").limit("l1", "scope_1", "ad_1", 90, reason=(
            "Signed account finance terms for this full $90 booking. Contribution is $9.20 per qualifying order."))
        cc = f.run()
        st = cc.structures[0]
        self.assertEqual((st.kind, st.require_positive_net), ("full_budget_alternatives", True))
        vt = cc.value_terms[0]
        self.assertEqual((vt.source, vt.net_per_outcome_usd), ("limit_terms", Decimal("-0.30")))
        self.assertEqual(cc.decision("ad_1@scope_1").verdict, Verdict.ELIGIBLE)   # the optimizer decides on net

    def test_contribution_terms_effective_after_cutoff_hold(self):
        q = ("The signed contribution terms published and effective on 2026-06-20 are $22 per qualifying unit for "
             "ad_1 and $25 for ad_2.")
        cc = base(2).q(q).set(objective="net_value").run()
        self.assertEqual(cc.decision("ad_1@scope_1").primary_reason, "value_terms_not_effective")

    def test_fixed_option_plan_holds_all_and_never_eligible(self):
        cc = base(2).q("The signed media plan offers three fixed booking options.").run()
        self.assertTrue(all(d.verdict is Verdict.HELD for d in cc.decisions))

    def test_secondary_restated_conflict_holds_rather_than_choosing(self):
        cc = base(1).q("Which creative earns the next $50 when the client caps the refund rate at 12%?").run()
        self.assertEqual(cc.decision("ad_1@scope_1").primary_reason, "text_limit_conflicts_with_request")


class Determinism(unittest.TestCase):
    def test_same_input_same_digest_and_order(self):
        def build():
            f = base(3).q("The shared cap covers ad_1 and ad_2 together. The shared cap published and effective "
                          "on 2026-06-01 is $60.")
            f.limit("l1", "scope_1", "ad_3", 0)
            return f.run()
        a, b = build(), build()
        self.assertEqual(a.digest(), b.digest())
        self.assertEqual([d.candidate_id for d in a.decisions], [d.candidate_id for d in b.decisions])

    def test_every_held_or_rejected_candidate_has_a_reason(self):
        cc = base(2, scope_cap=0).run()
        for d in cc.decisions:
            if d.verdict is not Verdict.ELIGIBLE:
                self.assertTrue(d.primary_reason and d.reasons)


if __name__ == "__main__":
    unittest.main()
