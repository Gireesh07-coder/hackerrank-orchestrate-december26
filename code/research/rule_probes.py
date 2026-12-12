"""Reproduce the numbers cited in code/business_rule_investigation.md (read-only).

Run from the repository root:  python3 code/research/rule_probes.py
"""
import collections as C
import csv
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from campaign_agent.dataset import Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402
from campaign_agent.temporal import Status  # noqa: E402

ds = Dataset.from_dir()
EV = {c: build_case_evidence(ds, c) for c in ds.requests}
SAMPLE = {r["case_id"]: r for r in csv.DictReader(open(os.path.join(ds.root, "sample_output.csv")))}
out = {}

# Q1 uncapped scopes
cap = C.Counter((s.eligible, s.cap_usd is None) for ev in EV.values() for s in ev.scopes)
unc = [(c, s) for c, ev in EV.items() for s in ev.eligible_scopes() if s.cap_usd is None]
out["Q1"] = {
    "scopes_by_(eligible,cap_is_null)": {str(k): v for k, v in cap.items()},
    "eligible_uncapped_scopes": len(unc),
    "cases_with_eligible_uncapped": len({c for c, _ in unc}),
    "of_which_sample": sum(ds.requests[c].is_sample for c, _ in unc),
    "uncapped_with_no_ad_limit": sum(1 for _, s in unc if not s.limits),
}

# Q2 overdue pending (settles_on <= as_of with no visible settled report), every delivery a case sees
ov = 0
for c, ev in EV.items():
    for d in ev.all_deliveries() if hasattr(ev, "all_deliveries") else [d for s in ev.scopes for d in s.deliveries] + list(ev.peer_deliveries):
        for res in (d.outcome, d.secondary):
            if res.status is Status.PENDING and res.settles_on and res.settles_on <= ev.request.as_of:
                ov += 1
out["Q2"] = {"overdue_pending_resolutions": ov}

# Q3 older settled values when the latest visible secondary is pending
older = [(c, d.delivery.delivery_id, d.secondary.source_id, d.secondary.latest_settled_id)
         for c, ev in EV.items() for s in ev.eligible_scopes() for d in s.deliveries
         if d.secondary.status is Status.PENDING and d.secondary.latest_settled_id]
pend_samples = sum(1 for row in SAMPLE.values() for m in json.loads(row["decision_metrics_json"])
                   if m["secondary"]["status"] == "pending")
pend_null = sum(1 for row in SAMPLE.values() for m in json.loads(row["decision_metrics_json"])
                if m["secondary"]["status"] == "pending" and m["secondary"]["value"] is None and m["secondary"]["meets_limit"] is None)
hist = [c for c, r in ds.requests.items() if "settled historical secondary rate" in r.question]
out["Q3"] = {
    "eligible_pending_with_older_settled": older,
    "sample_pending_secondaries": pend_samples, "of_which_value_and_meets_limit_null": pend_null,
    "settled_historical_wording_cases": len(hist),
    "their_secondary_statuses": dict(C.Counter(d.secondary.status.name for c in hist for s in EV[c].eligible_scopes() for d in s.deliveries)),
}

# Q4 peer visibility
fut = [(c, d.delivery_id) for c, r in ds.requests.items()
       for d in (x for l in ds.deliveries_by_scope.values() for x in l)
       if d.ad_id in {a.ad_id for a in EV[c].peer_ads} and d.delivery_date > r.as_of]
late_peer = sum(1 for c, ev in EV.items() for d in ev.peer_deliveries
                for x in ds.outcomes_by_delivery.get(d.delivery.delivery_id, []) + ds.secondaries_by_delivery.get(d.delivery.delivery_id, [])
                if x.reported_on > ev.request.as_of)
cited = [c for c, did in fut if c in SAMPLE and did in json.dumps(SAMPLE[c])]
out["Q4"] = {"peer_deliveries_after_as_of": len(fut), "cases": sorted({c for c, _ in fut}),
             "cited_in_sample_output": cited, "visible_peer_deliveries_with_post_cutoff_reports": late_peer}

# Q5 A/B cutoff
mixed = [k for k, rows in ds.ab_rows_by_comparison.items() if len({r.reported_on for r in rows}) > 1]
hidden = sum(ev.hidden_comparisons for ev in EV.values())
late_arm = [(c, cmp.comparison_id, did) for c, ev in EV.items() for cmp in ev.comparisons for dids in cmp.arms.values() for did in dids
            if any(x.reported_on > ev.request.as_of for x in ds.outcomes_by_delivery.get(did, []) + ds.secondaries_by_delivery.get(did, []))]
out["Q5"] = {"comparisons": len(ds.ab_rows_by_comparison), "with_mixed_row_dates": len(mixed),
             "case_comparisons_hidden_by_cutoff": hidden, "arm_deliveries_with_post_cutoff_reports": len(late_arm),
             "examples": late_arm[:6]}

# Q6 remaining_capacity
L = [l for ls in ds.limits_by_scope.values() for l in ls]
out["Q6"] = {"limit_rows": len(L),
             "capacity_values": dict(C.Counter(l.remaining_capacity for l in L if l.remaining_capacity is not None)),
             "zero_capacity_spend_values": dict(C.Counter(l.max_spend_usd for l in L if l.remaining_capacity == 0)),
             "nonzero_rows": [(l.limit_id, l.max_spend_usd, l.remaining_capacity, l.reason) for l in L if l.remaining_capacity],
             "case_01_sample_allocations": json.loads(SAMPLE["case_01"]["allocations_json"])}

print(json.dumps(out, indent=1, default=str))
