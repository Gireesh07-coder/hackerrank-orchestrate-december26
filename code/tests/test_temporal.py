"""Unit tests for the temporal rules using small synthetic fixtures only.

These tests never read the real dataset, so they pin the rules themselves.
"""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from campaign_agent.dataset import Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402
from campaign_agent.invariants import check_case_evidence  # noqa: E402
from campaign_agent.records import AdLimit, DataError, OutcomeReport, Request, SecondaryReport, parse_date  # noqa: E402
from campaign_agent.temporal import (  # noqa: E402
    Status, nonqualifying_reason, resolve_limits, resolve_outcome, resolve_secondary, visible,
)

D = dt.date.fromisoformat
AS_OF = D("2026-06-05")


def out(rid, count, rep, *, event="ev", stage="outcome", settles=None, definition=None, delivery="d1"):
    return OutcomeReport(rid, delivery, event, stage, count, D(rep), D(settles) if settles else None, definition)


def sec(rid, num, den, rep, *, settles=None, metric="m", delivery="d1", window=7):
    return SecondaryReport(rid, delivery, metric, num, den, window, D(rep), D(settles) if settles else None)


def lim(lid, spend, eff, rep, *, cap_units=None, scope="s1", ad="a1"):
    return AdLimit(lid, scope, ad, spend, cap_units, D(eff), D(rep), "reason")


class VisibilityTests(unittest.TestCase):
    def test_boundary_is_inclusive(self):
        self.assertTrue(visible(D("2026-06-05"), AS_OF))
        self.assertTrue(visible(D("2026-06-04"), AS_OF))
        self.assertFalse(visible(D("2026-06-06"), AS_OF))

    def test_strict_date_parsing(self):
        self.assertEqual(parse_date("2026-01-02", "f"), D("2026-01-02"))
        for bad in ("2026-1-2", "02/01/2026", "2026-13-01", "20260102"):
            with self.assertRaises(DataError):
                parse_date(bad, "f")
        with self.assertRaises(DataError):
            parse_date("", "f")
        self.assertIsNone(parse_date("", "f", required=False))


class OutcomeTests(unittest.TestCase):
    def test_single_confirmed(self):
        r = resolve_outcome([out("o1", 12, "2026-05-29")], "d1", "ev", AS_OF)
        self.assertEqual((r.status, r.count, r.source_id), (Status.CONFIRMED, 12, "o1"))

    def test_report_after_cutoff_is_invisible_and_only_counted(self):
        r = resolve_outcome([out("o1", 69, "2026-06-01"), out("o2", 39, "2026-06-06", definition="Signed review replacing the cumulative snapshot.")], "d1", "ev", AS_OF)
        self.assertEqual((r.count, r.source_id, r.hidden_after_cutoff), (69, "o1", 1))
        self.assertEqual(r.superseded_ids, ())

    def test_signed_review_before_cutoff_supersedes_cumulative(self):
        r = resolve_outcome([out("o1", 228, "2026-05-16"), out("o2", 108, "2026-05-18", definition="Signed review replacing the cumulative snapshot.")], "d1", "ev", AS_OF)
        self.assertEqual((r.count, r.source_id, r.superseded_ids), (108, "o2", ("o1",)))

    def test_operational_export_never_qualifies_even_if_latest(self):
        reps = [out("o1", 23, "2026-06-01", definition="Signed seven-day reconciliation."),
                out("o2", 27, "2026-06-05", definition="Operational dashboard export. Rolling 14-day request submissions.")]
        r = resolve_outcome(reps, "d1", "ev", AS_OF)
        self.assertEqual((r.count, r.source_id), (23, "o1"))
        self.assertEqual(r.excluded, (("o2", "operational_export"),))

    def test_placeholder_and_planning_attribution_excluded(self):
        self.assertEqual(nonqualifying_reason("Dashboard placeholder. The signed report controls."), "dashboard_placeholder")
        self.assertEqual(nonqualifying_reason("Planning deck labels this result as ad_97. This is a planning attribution."), "planning_attribution")
        self.assertEqual(nonqualifying_reason("Provisional browser-session completions."), "provisional_session_count")
        self.assertIsNone(nonqualifying_reason("Final unique qualifying outcomes after reconciliation."))
        self.assertIsNone(nonqualifying_reason(None))

    def test_only_nonqualifying_records_is_unavailable_not_zero(self):
        r = resolve_outcome([out("o1", 0, "2026-06-01", definition="Dashboard placeholder.")], "d1", "ev", AS_OF)
        self.assertEqual((r.status, r.count, r.reason), (Status.UNAVAILABLE, None, "only_nonqualifying_records"))

    def test_pending_is_not_zero(self):
        r = resolve_outcome([out("o1", None, "2026-06-03", settles="2026-06-08")], "d1", "ev", AS_OF)
        self.assertIs(r.status, Status.PENDING)
        self.assertIsNone(r.count)
        self.assertFalse(r.is_zero)
        self.assertTrue(r.settles_after(D("2026-06-07")))
        self.assertFalse(r.settles_after(D("2026-06-08")))

    def test_confirmed_zero_is_zero(self):
        reps = [out("o1", None, "2026-06-01", settles="2026-06-03", definition="Qualification review still open for this cohort."),
                out("o2", 0, "2026-06-05", definition="Final unique qualifying outcomes after reconciliation.")]
        r = resolve_outcome(reps, "d1", "ev", AS_OF)
        self.assertEqual((r.status, r.count, r.reason, r.superseded_ids), (Status.CONFIRMED, 0, "confirmed_zero", ("o1",)))
        self.assertTrue(r.is_zero)

    def test_pending_whose_settlement_arrives_after_cutoff_stays_pending(self):
        reps = [out("o1", None, "2026-06-01", settles="2026-06-03"), out("o2", 20, "2026-06-06")]
        r = resolve_outcome(reps, "d1", "ev", AS_OF)
        self.assertEqual((r.status, r.reason, r.hidden_after_cutoff), (Status.PENDING, "pending_overdue_no_settled_report", 1))

    def test_funnel_and_other_events_ignored(self):
        reps = [out("f1", 500, "2026-06-01", stage="funnel"), out("x1", 7, "2026-06-01", event="other")]
        r = resolve_outcome(reps, "d1", "ev", AS_OF)
        self.assertEqual((r.status, r.reason), (Status.UNAVAILABLE, "no_report"))

    def test_only_future_reports(self):
        r = resolve_outcome([out("o1", 5, "2026-06-09")], "d1", "ev", AS_OF)
        self.assertEqual((r.status, r.reason, r.hidden_after_cutoff), (Status.UNAVAILABLE, "only_reported_after_cutoff", 1))


class SecondaryTests(unittest.TestCase):
    def test_confirmed_rate_unrounded(self):
        r = resolve_secondary([sec("s1", 1, 30, "2026-06-04")], "d1", "m", AS_OF)
        self.assertEqual(r.status, Status.CONFIRMED)
        self.assertAlmostEqual(r.rate_pct, 100 / 30)

    def test_pending_keeps_denominator_and_ignores_later_settlement(self):
        reps = [sec("s1", None, 28, "2026-06-05", settles="2026-06-08"), sec("s2", 0, 28, "2026-06-08")]
        r = resolve_secondary(reps, "d1", "m", AS_OF)
        self.assertEqual((r.status, r.numerator, r.denominator, r.source_id, r.hidden_after_cutoff), (Status.PENDING, None, 28, "s1", 1))
        self.assertIsNone(r.rate_pct)
        self.assertTrue(r.settles_after(D("2026-06-07")))

    def test_measured_zero_numerator_is_confirmed_zero_rate(self):
        r = resolve_secondary([sec("s1", 0, 17, "2026-06-01")], "d1", "m", AS_OF)
        self.assertEqual((r.status, r.rate_pct), (Status.CONFIRMED, 0.0))

    def test_zero_denominator_is_unavailable(self):
        r = resolve_secondary([sec("s1", 0, 0, "2026-06-01")], "d1", "m", AS_OF)
        self.assertEqual((r.status, r.reason, r.rate_pct), (Status.UNAVAILABLE, "zero_denominator", None))

    def test_latest_settled_tracked_when_latest_is_pending(self):
        reps = [sec("s1", 3, 50, "2026-05-20"), sec("s2", None, 60, "2026-06-02", settles="2026-06-09")]
        r = resolve_secondary(reps, "d1", "m", AS_OF)
        self.assertEqual((r.status, r.latest_settled_id, r.superseded_ids), (Status.PENDING, "s1", ("s1",)))
        self.assertAlmostEqual(r.latest_settled_rate_pct, 6.0)

    def test_missing_metric_unavailable(self):
        r = resolve_secondary([sec("s1", 1, 10, "2026-06-01", metric="other")], "d1", "m", AS_OF)
        self.assertEqual((r.status, r.reason), (Status.UNAVAILABLE, "no_report"))


class LimitTests(unittest.TestCase):
    def test_latest_effective_wins_and_future_is_scheduled(self):
        rows = [lim("l1", 93, "2026-06-01", "2026-06-01"), lim("l2", 83, "2026-06-04", "2026-06-04"),
                lim("l3", 40, "2026-06-08", "2026-06-05"), lim("l4", 10, "2026-06-09", "2026-06-09")]
        r = resolve_limits(rows, "s1", "a1", AS_OF)
        self.assertEqual(r.active.limit_id, "l2")
        self.assertEqual([l.limit_id for l in r.superseded], ["l1"])
        self.assertEqual([l.limit_id for l in r.scheduled], ["l3"])
        self.assertEqual(r.hidden_after_cutoff, 1)
        self.assertEqual(r.max_spend_usd, 83)

    def test_effective_on_as_of_is_in_force(self):
        r = resolve_limits([lim("l1", 55, "2026-06-05", "2026-06-05")], "s1", "a1", AS_OF)
        self.assertEqual(r.active.limit_id, "l1")

    def test_zero_spend_or_zero_capacity_blocks(self):
        self.assertTrue(resolve_limits([lim("l1", 0, "2026-06-01", "2026-06-01", cap_units=0)], "s1", "a1", AS_OF).blocked)
        self.assertTrue(resolve_limits([lim("l1", 50, "2026-06-01", "2026-06-01", cap_units=0)], "s1", "a1", AS_OF).blocked)
        self.assertFalse(resolve_limits([lim("l1", 50, "2026-06-01", "2026-06-01", cap_units=12)], "s1", "a1", AS_OF).blocked)

    def test_published_future_release_does_not_unblock_today(self):
        rows = [lim("l1", 0, "2026-06-04", "2026-06-04", cap_units=0), lim("l2", 125, "2026-06-09", "2026-06-05")]
        r = resolve_limits(rows, "s1", "a1", AS_OF)
        self.assertTrue(r.blocked)
        self.assertEqual([l.limit_id for l in r.scheduled], ["l2"])

    def test_no_limit(self):
        r = resolve_limits([lim("l1", 5, "2026-06-01", "2026-06-01", ad="a2")], "s1", "a1", AS_OF)
        self.assertIsNone(r.active)
        self.assertIsNone(r.max_spend_usd)
        self.assertFalse(r.blocked)


def _fixture():
    req = dict(case_id="c1", campaign_id="k1", question="Compare delivery_9 and ad_2 in scope_2; see ab-test_1.",
               as_of="2026-06-05", decision_deadline="2026-06-07", budget_usd="100", objective="cost_per_outcome",
               success_event="ev", outcome_value_usd="", incentive_cost_usd="", secondary_metric="m",
               secondary_operator="<=", secondary_limit_pct="10")
    scopes = [
        dict(scope_id="scope_1", case_id="c1", country="US", region="A", audience="x", platform="p", channel="c", eligible=1, max_spend_usd=None),
        dict(scope_id="scope_2", case_id="c1", country="US", region="A", audience="x 18-24", platform="p", channel="c", eligible=0, max_spend_usd=None),
        dict(scope_id="scope_p", case_id=None, country="US", region="A", audience="peer", platform="p", channel="c", eligible=None, max_spend_usd=None),
    ]
    ads = [dict(ad_id="ad_1", campaign_id="k1", media_path="", ad_source="campaign", brand="B"),
           dict(ad_id="ad_2", campaign_id="k1", media_path="", ad_source="campaign", brand="B"),
           dict(ad_id="ad_9", campaign_id="k1", media_path="", ad_source="peer", brand="P")]
    dl = lambda i, s, a, date: dict(delivery_id=f"delivery_{i}", scope_id=s, delivery_date=date, impressions=1, clicks=1, spend_usd=10.0, ad_id=a)  # noqa: E731
    deliveries = [dl(1, "scope_1", "ad_1", "2026-05-20"), dl(2, "scope_1", "ad_2", "2026-05-20"),
                  dl(3, "scope_2", "ad_2", "2026-05-20"), dl(4, "scope_1", "ad_1", "2026-06-06"),
                  dl(9, "scope_p", "ad_9", "2026-05-01")]
    o = lambda rid, d, c, rep, **k: dict(report_id=rid, delivery_id=d, event=k.get("event", "ev"), stage=k.get("stage", "outcome"), count=c, reported_on=rep, settles_on=k.get("settles"), measurement_definition=k.get("md"))  # noqa: E731
    outcomes = [o("o1", "delivery_1", 5, "2026-05-25"), o("o2", "delivery_2", None, "2026-06-01", settles="2026-06-09"),
                o("o3", "delivery_3", 9, "2026-05-25"), o("o4", "delivery_4", 3, "2026-06-07")]
    secondaries = [dict(report_id="s1", delivery_id="delivery_1", metric="m", numerator=0, denominator=5, window_days=3, reported_on="2026-05-28"),
                   dict(report_id="s2", delivery_id="delivery_1", metric="m2", numerator=1, denominator=5, window_days=3, reported_on="2026-05-28")]
    ab = [dict(comparison_id="ab-test_1", arm_id="arm_01", delivery_id="delivery_1", assignment_method="", changed_element="", held_fixed="", reported_on="2026-06-01"),
          dict(comparison_id="ab-test_1", arm_id="arm_02", delivery_id="delivery_2", assignment_method="", changed_element="", held_fixed="", reported_on="2026-06-01"),
          dict(comparison_id="ab-test_1", arm_id="arm_02", delivery_id="delivery_3", assignment_method="", changed_element="", held_fixed="", reported_on="2026-06-01"),
          dict(comparison_id="ab-test_2", arm_id="arm_01", delivery_id="delivery_1", assignment_method="", changed_element="", held_fixed="", reported_on="2026-06-06")]
    limits = [dict(limit_id="l1", scope_id="scope_1", ad_id="ad_1", max_spend_usd=40, remaining_capacity=None, effective_on="2026-06-01", reported_on="2026-06-01", reason="r")]
    segs = [dict(segment_report_id="v1", delivery_id="delivery_1", segment_start_ms=0, segment_end_ms=3000, playbacks_at_start=10, playbacks_at_end=5, cta_clicks=1, reported_on="2026-05-22"),
            dict(segment_report_id="v2", delivery_id="delivery_1", segment_start_ms=3000, segment_end_ms=4000, playbacks_at_start=5, playbacks_at_end=4, cta_clicks=1, reported_on="2026-06-06")]
    rows = dict(case_scopes=scopes, ads=ads, delivery_report=deliveries, outcome_reports=outcomes,
                secondary_reports=secondaries, ad_limits=limits, ab_tests=ab, video_segment_metrics=segs)
    return Dataset.from_rows(rows, [req])


class EvidenceBuilderTests(unittest.TestCase):
    def setUp(self):
        self.ds = _fixture()
        self.ev = build_case_evidence(self.ds, "c1")

    def test_integrity_and_invariants(self):
        self.assertEqual(self.ds.integrity_issues(), [])
        self.assertEqual(check_case_evidence(self.ev), [])

    def test_future_delivery_excluded(self):
        s1 = self.ev.scopes[0]
        self.assertEqual([d.delivery.delivery_id for d in s1.deliveries], ["delivery_1", "delivery_2"])
        self.assertEqual(s1.future_deliveries, 1)

    def test_uncapped_scope_is_none_not_zero(self):
        self.assertIsNone(self.ev.scopes[0].cap_usd)
        self.assertEqual([s.scope.scope_id for s in self.ev.eligible_scopes()], ["scope_1"])

    def test_pending_vs_confirmed_and_dual_metric(self):
        d1, d2 = self.ev.scopes[0].deliveries
        self.assertEqual((d1.outcome.status, d1.outcome.count), (Status.CONFIRMED, 5))
        self.assertEqual(d2.outcome.status, Status.PENDING)
        self.assertEqual(d1.secondary.rate_pct, 0.0)
        self.assertIn("m2", d1.other_secondary)
        self.assertEqual(d2.secondary.status, Status.UNAVAILABLE)

    def test_comparisons_visibility_pooling_and_contamination(self):
        self.assertEqual([c.comparison_id for c in self.ev.comparisons], ["ab-test_1"])
        self.assertEqual(self.ev.hidden_comparisons, 1)
        c = self.ev.comparisons[0]
        self.assertEqual(c.pooled_arms, ("arm_02",))
        self.assertEqual(c.deliveries_outside_eligible_scopes, ("delivery_3",))

    def test_segments_filtered_by_cutoff(self):
        self.assertEqual([s.segment_report_id for s in self.ev.scopes[0].deliveries[0].segments], ["v1"])

    def test_references_classified(self):
        refs = {(r.kind, r.ref_id): r.status for r in self.ev.references}
        self.assertEqual(refs[("delivery", "delivery_9")], "peer")
        self.assertEqual(refs[("ad", "ad_2")], "campaign_ad")
        self.assertEqual(refs[("scope", "scope_2")], "own_ineligible")
        self.assertEqual(refs[("comparison", "ab-test_1")], "visible")

    def test_peer_deliveries_collected(self):
        self.assertEqual([d.delivery.delivery_id for d in self.ev.peer_deliveries], ["delivery_9"])

    def test_visible_source_ids_exclude_post_cutoff(self):
        ids = self.ev.visible_source_ids()
        self.assertIn("o1", ids)
        self.assertIn("l1", ids)
        self.assertNotIn("o4", ids)       # future delivery's report
        self.assertNotIn("v2", ids)       # post-cutoff segment
        self.assertNotIn("ab-test_2", ids)


class SchemaValidationTests(unittest.TestCase):
    BASE = dict(case_id="c", campaign_id="k", question="q", as_of="2026-06-05", decision_deadline="2026-06-07",
                budget_usd="10", objective="cost_per_outcome", success_event="e", outcome_value_usd="",
                incentive_cost_usd="", secondary_metric="m", secondary_operator="<=", secondary_limit_pct="5")

    def test_valid(self):
        r = Request.from_row(dict(self.BASE), False)
        self.assertIsNone(r.outcome_value_usd)

    def test_rejects_bad_rows(self):
        for patch in ({"objective": "x"}, {"secondary_operator": "<"}, {"decision_deadline": "2026-06-01"},
                      {"budget_usd": "-1"}, {"as_of": "06/05/2026"}):
            with self.assertRaises(DataError, msg=str(patch)):
                Request.from_row({**self.BASE, **patch}, False)

    def test_duplicate_ids_rejected(self):
        with self.assertRaises(DataError):
            Dataset.from_rows({"ads": [dict(ad_id="a", campaign_id="k", ad_source="campaign", brand="b")] * 2})

    def test_integrity_reports_dangling_references(self):
        ds = Dataset.from_rows({"delivery_report": [dict(delivery_id="d", scope_id="nope", delivery_date="2026-01-01",
                                                         impressions=0, clicks=0, spend_usd=0, ad_id="nope")]})
        issues = ds.integrity_issues()
        self.assertTrue(any("unknown scope" in i for i in issues))
        self.assertTrue(any("unknown ad" in i for i in issues))


if __name__ == "__main__":
    unittest.main()
