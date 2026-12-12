"""Regression tests against the real (read-only) kickoff dataset.

Expected values were checked by hand against the raw SQLite rows during the
research phase (see code/case_intelligence.md); they pin the temporal engine to
the concrete traps observed in the scored and sample requests.
"""
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
sys.path.insert(0, CODE)

from campaign_agent.dataset import Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402
from campaign_agent.invariants import check_case_evidence  # noqa: E402
from campaign_agent.temporal import Status  # noqa: E402

DS = None


def setUpModule():
    global DS
    DS = Dataset.from_dir()


def deliveries(case_id):
    ev = build_case_evidence(DS, case_id)
    return ev, {d.delivery.delivery_id: (s, d) for s in ev.scopes for d in s.deliveries}


class WholeDatasetTests(unittest.TestCase):
    def test_counts_and_integrity(self):
        self.assertEqual(len(DS.requests), 537)
        self.assertEqual(sum(1 for r in DS.requests.values() if r.is_sample), 37)
        self.assertEqual(len(DS.briefs), 30)
        self.assertEqual(DS.integrity_issues(), [])

    def test_every_case_passes_invariants(self):
        bad = {c: v for c in DS.requests if (v := check_case_evidence(build_case_evidence(DS, c)))}
        self.assertEqual(bad, {})

    def test_digest_is_deterministic_across_processes_and_cwd(self):
        cmd = [sys.executable, os.path.join(CODE, "evidence_cli.py"), "--all", "--digest"]
        a = subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=CODE).stdout
        b = subprocess.run(cmd, capture_output=True, text=True, check=True, cwd="/").stdout
        self.assertEqual(a, b)
        import json
        report = json.loads(a)
        self.assertEqual((report["cases"], report["integrity_issues"], report["invariant_violations"]), (537, 0, 0))
        self.assertRegex(report["sha256"], r"^[0-9a-f]{64}$")


class Case01(unittest.TestCase):
    def test_full_picture(self):
        ev, m = deliveries("case_01")
        caps = {s.scope.scope_id: s.cap_usd for s in ev.eligible_scopes()}
        self.assertEqual(caps, {"scope_29": 110, "scope_110": 70})
        d3 = m["delivery_03"][1]
        self.assertEqual((d3.outcome.count, d3.outcome.source_id), (15, "outcome-report_06"))
        self.assertEqual((d3.secondary.status, d3.secondary.numerator, d3.secondary.denominator), (Status.CONFIRMED, 1, 30))
        self.assertEqual(len(d3.segments), 4)
        d4 = m["delivery_04"][1]
        self.assertEqual(d4.outcome.count, 9)
        self.assertEqual((d4.secondary.status, d4.secondary.source_id, d4.secondary.hidden_after_cutoff),
                         (Status.PENDING, "secondary-report_04", 1))
        s110 = m["delivery_01"][0]
        self.assertEqual(s110.limits["ad_12"].active.limit_id, "ad-limit_01")
        self.assertEqual([c.comparison_id for c in ev.comparisons], ["ab-test_01"])
        self.assertEqual(ev.comparisons[0].pooled_arms, ())


class SupersedingAndCutoff(unittest.TestCase):
    def test_case_164_operational_export_excluded(self):
        o = deliveries("case_164")[1]["delivery_923"][1].outcome
        self.assertEqual((o.count, o.source_id, o.hidden_after_cutoff), (23, "outcome-report_1879", 1))
        self.assertEqual(o.excluded, (("outcome-report_5212", "operational_export"),))

    def test_case_54_signed_review_supersedes(self):
        o = deliveries("case_54")[1]["delivery_825"][1].outcome
        self.assertEqual((o.count, o.source_id, o.superseded_ids), (108, "outcome-report_1654", ("outcome-report_1651",)))

    def test_case_65_later_correction_hidden(self):
        o = deliveries("case_65")[1]["delivery_840"][1].outcome
        self.assertEqual((o.count, o.source_id, o.hidden_after_cutoff), (69, "outcome-report_1686", 1))

    def test_case_55_pending_settles_to_confirmed_zero(self):
        o = deliveries("case_55")[1]["delivery_828"][1].outcome
        self.assertEqual((o.status, o.count, o.reason, o.superseded_ids),
                         (Status.CONFIRMED, 0, "confirmed_zero", ("outcome-report_1660",)))

    def test_case_37_planning_attribution_not_used(self):
        # outcome-report_2773 credits ad_97 with 154 (funnel stage, planning event);
        # the delivery-level qualifying outcome is outcome-report_2770 = 88.
        from campaign_agent.temporal import nonqualifying_reason
        d = deliveries("case_37")[1]["delivery_1315"][1]
        self.assertEqual((d.outcome.count, d.outcome.source_id), (88, "outcome-report_2770"))
        deck = [f for f in d.funnel if f.report_id == "outcome-report_2773"]
        self.assertEqual(len(deck), 1)
        self.assertEqual(nonqualifying_reason(deck[0].measurement_definition), "planning_attribution")


class PendingVsConfirmedTwins(unittest.TestCase):
    def test_case_43_vs_case_139(self):
        a = deliveries("case_43")[1]["delivery_820"][1].outcome
        b = deliveries("case_139")[1]["delivery_901"][1].outcome
        self.assertEqual((a.status, a.count), (Status.CONFIRMED, 20))
        self.assertEqual((b.status, b.count), (Status.PENDING, None))

    def test_case_642_secondary_pending_before_deadline(self):
        ev, m = deliveries("case_642")
        s = m["delivery_2483"][1].secondary
        self.assertIs(s.status, Status.PENDING)
        self.assertFalse(s.settles_after(ev.request.decision_deadline))

    def test_case_85_secondary_settles_after_deadline(self):
        ev, m = deliveries("case_85")
        s = m["delivery_655"][1].secondary
        self.assertIs(s.status, Status.PENDING)
        self.assertTrue(s.settles_after(ev.request.decision_deadline))


class Limits(unittest.TestCase):
    def test_case_82_effective_dating(self):
        m = deliveries("case_82")[1]
        lim = next(s for s, _ in m.values() if s.scope.scope_id == "scope_1381").limits["ad_135"]
        self.assertEqual(lim.active.limit_id, "ad-limit_490")
        self.assertEqual([l.limit_id for l in lim.scheduled], ["ad-limit_492"])
        self.assertEqual([l.limit_id for l in lim.superseded], ["ad-limit_489"])
        self.assertFalse(lim.blocked)

    def test_case_62_blocked_until_scheduled_release(self):
        ev = build_case_evidence(DS, "case_62")
        lim = next(s for s in ev.scopes if s.scope.scope_id == "scope_674").limits["ad_135"]
        self.assertEqual(lim.active.limit_id, "ad-limit_138")
        self.assertTrue(lim.blocked)
        self.assertEqual([l.limit_id for l in lim.scheduled], ["ad-limit_139"])


class EligibilityAndReferences(unittest.TestCase):
    def test_case_02_scope_35_ineligible(self):
        ev = build_case_evidence(DS, "case_02")
        s35 = [s for s in ev.scopes if s.scope.scope_id == "scope_35"]
        self.assertEqual(len(s35), 1)
        self.assertFalse(s35[0].eligible)
        self.assertNotIn("scope_35", [s.scope.scope_id for s in ev.eligible_scopes()])

    def test_case_46_reference_own_ineligible(self):
        refs = {r.ref_id: r.status for r in build_case_evidence(DS, "case_46").references}
        self.assertEqual(refs["delivery_1963"], "own_ineligible")

    def test_case_68_reference_peer(self):
        refs = {r.ref_id: r.status for r in build_case_evidence(DS, "case_68").references}
        self.assertEqual(refs["delivery_1977"], "peer")


class BriefMapping(unittest.TestCase):
    def test_every_request_has_a_brief(self):
        missing = {r.campaign_id for r in DS.requests.values()} - set(DS.briefs)
        self.assertEqual(missing, set())
        for b in DS.briefs.values():
            self.assertFalse(os.path.isabs(b.path))


if __name__ == "__main__":
    unittest.main()
