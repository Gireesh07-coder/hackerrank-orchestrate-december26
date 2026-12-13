"""P2.1 decision metrics against the real (read-only) kickoff dataset.

* All 537 cases: computed, independently validated, deterministic.
* All 37 worked samples: compared field by field with ``sample_output.csv``.
  Expected sample values are read from the file and never edited; the one
  known difference (case_01 does not cite outcome-report_08) is pinned and
  explained below.
* Projections agree with the P1.3 optimizer for every funded booking option.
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

from campaign_agent.allocation.constraints import evaluate  # noqa: E402
from campaign_agent.allocation.optimizer import optimize  # noqa: E402
from campaign_agent.dataset import DEFAULT_DATASET_DIR, Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402
from campaign_agent.report import (Basis, MetricStatus, Rounding, build_case_metrics, contract_entry,  # noqa: E402
                                   digest, validate_case_metrics)

DS = EV = CC = CM = None

# Known, explained sample differences: (case, field, ours-only IDs). case_01 is the hand-written contract example
# (discovery §2.1/§2.4): its evidence_refs list cites outcome-report_09 for ad_13@scope_110 but not
# outcome-report_08, the governing outcome report of ad_12@scope_110, which our metrics do use.
KNOWN_REF_DIFFERENCES = {("case_01", "outcome_reports"): ({"outcome-report_08"}, set())}


def setUpModule():
    global DS, EV, CC, CM
    DS = Dataset.from_dir()
    EV = {c: build_case_evidence(DS, c) for c in DS.requests}
    CC = {c: evaluate(DS, EV[c]) for c in DS.requests}
    CM = {c: build_case_metrics(EV[c], CC[c]) for c in DS.requests}


def _dec(x):
    return None if x is None else Decimal(str(x))


class AllCases(unittest.TestCase):
    def test_every_case_validates_independently(self):
        self.assertEqual(len(CM), 537)
        for c, cm in CM.items():
            rep = validate_case_metrics(DS, cm)
            self.assertTrue(rep.ok, (c, rep.errors[:5]))

    def test_one_entry_per_p11_candidate(self):
        n = 0
        for c, cm in CM.items():
            self.assertEqual([e.candidate_id for e in cm.entries],
                             [x.candidate_id for x in CC[c].candidates.candidates], c)
            n += len(cm.entries)
        self.assertEqual(n, 1377)

    def test_status_counts(self):
        q, cpo, sec = collections.Counter(), collections.Counter(), collections.Counter()
        for cm in CM.values():
            for e in cm.entries:
                q[(e.qualifying_outcomes.status.value, e.qualifying_outcomes.value_state.value)] += 1
                cpo[(e.metric("cost_per_outcome").status.value, e.metric("cost_per_outcome").reason)] += 1
                sec[e.secondary.rate.status.value] += 1
        self.assertEqual(q, {("confirmed", "measured"): 1336, ("confirmed", "measured_zero"): 10,
                             ("pending", "pending"): 31})
        self.assertEqual(cpo[("unavailable", "zero_qualifying_outcomes")], 10)
        self.assertEqual(sec, {"confirmed": 1301, "pending": 76})

    def test_no_contradictory_input_and_no_p12_value_disagreement(self):
        for c, cm in CM.items():
            for e in cm.entries:
                self.assertFalse([f for f in e.flags if f.startswith(("invalid_input", "value_term_differs"))], c)

    def test_net_value_cases(self):
        stat = collections.Counter()
        for cm in CM.values():
            for e in cm.entries:
                if e.objective == "net_value":
                    stat[(e.primary.status.value, e.primary.reason)] += 1
                else:
                    self.assertIs(e.metric("net_value").status, MetricStatus.NOT_APPLICABLE)
        self.assertEqual(sum(stat.values()), 132)
        self.assertEqual(stat[("confirmed", "contribution_terms_less_incentive")], 20)   # limit terms, D6
        self.assertNotIn("incentive_basis_contradictory", {r for _, r in stat})

    def test_case_55_measured_zero_with_settled_secondary(self):
        e = CM["case_55"].entry("ad_46@scope_338")
        self.assertEqual((e.primary.status, e.qualifying_outcomes.exact), (MetricStatus.UNAVAILABLE, 0))
        self.assertEqual((e.secondary.numerator, e.secondary.denominator, e.secondary.rate.reported,
                          e.secondary.meets_limit), (40, 725, Decimal("5.52"), True))
        self.assertIn(("outcome-report_1660", "superseded"), {(r.source_id, r.role) for r in e.evidence})

    def test_worst_case_bounds_are_projected(self):
        b = CM["case_642"].entry("ad_191@scope_1462").secondary
        self.assertEqual((b.rate.status, b.meets_limit, b.bound.worst.exact, b.bound.worst.basis),
                         (MetricStatus.PENDING, True, 2, Basis.PROJECTED))
        b = CM["case_643"].entry("ad_191@scope_1464").secondary
        self.assertEqual((b.meets_limit, b.bound.worst.exact), (False, 3))

    def test_second_safety_metric_reported(self):
        (name, s), = CM["case_382"].entry("ad_107@scope_525").other_secondary
        self.assertEqual((name, s.numerator, s.denominator, s.meets_limit), ("live_mode_misrouting_rate", 0, 376, True))

    def test_deterministic(self):
        for c in ("case_01", "case_55", "case_59", "case_642"):
            again = build_case_metrics(build_case_evidence(DS, c), evaluate(DS, build_case_evidence(DS, c)))
            self.assertEqual(digest(again), digest(CM[c]))


class Projections(unittest.TestCase):
    def test_agree_with_p13_for_every_funded_option(self):
        n = 0
        for c, cc in CC.items():
            for a in optimize(cc).allocations:
                if a.projected_outcomes is not None:
                    n += 1
                    (p,) = CM[c].entry(a.candidate_id).projections
                    self.assertEqual(p.outcomes.exact, a.projected_outcomes, c)
        self.assertEqual(n, 19)

    def test_spec_examples(self):
        p = CM["case_54"].entry("ad_41@scope_336").projections[0]
        self.assertEqual((p.price_usd, p.outcomes.reported), (Decimal("150"), Decimal("11")))
        p = CM["case_59"].entry("ad_101@scope_340").projections[0]
        self.assertEqual((p.outcomes.reported, p.net_value.reported, p.net_value.rounding),
                         (Decimal("21"), Decimal("46.65"), Rounding.FINANCIAL_HALF_UP))
        e = CM["case_59"].entry("ad_101@scope_340")
        self.assertIs(e.primary.basis, Basis.HISTORICAL)          # history kept beside the projection

    def test_counts(self):
        cnt = collections.Counter((p.outcomes.status.value, p.net_value is not None)
                                  for cm in CM.values() for e in cm.entries for p in e.projections)
        self.assertEqual(cnt, {("projected", False): 20, ("projected", True): 20})


class WorkedSamples(unittest.TestCase):
    def test_37_samples_field_by_field(self):
        n_cases = n_entries = 0
        fields = collections.Counter()
        diffs = []
        with open(os.path.join(DEFAULT_DATASET_DIR, "sample_output.csv"), encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                c = row["case_id"]
                n_cases += 1
                ours = {(e.ad_id, e.scope_id): contract_entry(e) for e in CM[c].entries}
                sample = json.loads(row["decision_metrics_json"])
                self.assertEqual({(s["ad_variant_id"], s["scope"]["scope_id"]) for s in sample}, set(ours), c)
                for s in sample:
                    n_entries += 1
                    m = ours[(s["ad_variant_id"], s["scope"]["scope_id"])]
                    checks = [(f"primary.{k}", s["primary"][k], m["primary"][k]) for k in ("name", "unit", "status")]
                    checks.append(("primary.value", _dec(s["primary"]["value"]), m["primary"]["value"]))
                    checks += [(f"secondary.{k}", s["secondary"][k], m["secondary"][k])
                               for k in ("name", "unit", "status", "operator", "meets_limit")]
                    checks += [("secondary.limit", _dec(s["secondary"]["limit"]), m["secondary"]["limit"]),
                               ("secondary.value", _dec(s["secondary"]["value"]), m["secondary"]["value"])]
                    checks += [(f"secondary.{k}", s["secondary"][k], m["secondary"][k])
                               for k in ("numerator", "denominator") if k in s["secondary"]]
                    if "qualifying_outcomes" in s:
                        checks.append(("qualifying_outcomes", s["qualifying_outcomes"], m["qualifying_outcomes"]))
                    if "spend_usd" in s:
                        checks.append(("spend_usd", _dec(s["spend_usd"]), m["spend_usd"]))
                    for name, want, got in checks:
                        fields[name] += 1
                        if want != got:
                            diffs.append((c, s["ad_variant_id"], name, want, got))
        self.assertEqual((n_cases, n_entries), (37, 270))
        self.assertEqual(diffs, [])
        self.assertEqual(fields["primary.value"], 270)
        self.assertEqual(fields["secondary.meets_limit"], 270)
        self.assertEqual(fields["qualifying_outcomes"], 266)
        self.assertEqual(fields["secondary.numerator"], 4)

    def test_half_even_ties_reproduced(self):
        """Every exact half-cent value among the sample entries is reported half-even (discovery §2.2: 10 ties)."""
        ties = []
        with open(os.path.join(DEFAULT_DATASET_DIR, "sample_output.csv"), encoding="utf-8") as fh:
            samples = {r["case_id"] for r in csv.DictReader(fh)}
        for c in samples:
            for e in CM[c].entries:
                for m in (e.primary, e.secondary.rate):
                    if m.exact is not None and (m.exact * 100).denominator == 2:
                        ties.append((c, e.candidate_id, m.name, m.exact, m.reported))
        self.assertEqual(len([t for t in ties if (t[3] * 100 - Fraction(1, 2)) % 2 == 0]), 10)  # tie where rules differ
        for c, cid, name, exact, rep in ties:
            down = Decimal(int(exact * 100 - Fraction(1, 2))) / 100
            want = down if int(down * 100) % 2 == 0 else down + Decimal("0.01")
            self.assertEqual(rep, want.quantize(Decimal("0.01")), (c, cid, name, exact))
        self.assertIn(Fraction(41, 8), {t[3] for t in ties})           # 5.125 -> 5.12

    def test_metric_evidence_ids_match_sample_refs(self):
        known_seen = set()
        with open(os.path.join(DEFAULT_DATASET_DIR, "sample_output.csv"), encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                c = row["case_id"]
                refs = {r["source_id"] for r in json.loads(row["evidence_refs_json"])}
                for table, prefix in (("secondary_reports", "secondary-report_"), ("outcome_reports",
                                                                                    "outcome-report_")):
                    used = {r.source_id for e in CM[c].entries for r in e.evidence
                            if r.table == table and r.role in ("used", "used_pending")}
                    sample = {x for x in refs if x.startswith(prefix)}
                    ours_only, sample_only = used - sample, sample - used
                    expected = KNOWN_REF_DIFFERENCES.get((c, table), (set(), set()))
                    self.assertEqual((ours_only, sample_only), expected, (c, table))
                    if (c, table) in KNOWN_REF_DIFFERENCES:
                        known_seen.add((c, table))
        self.assertEqual(known_seen, set(KNOWN_REF_DIFFERENCES))


if __name__ == "__main__":
    unittest.main()
