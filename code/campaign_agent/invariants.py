"""Independent post-conditions on reconstructed evidence.

These re-check the temporal rules from the raw records attached to each
resolution, so a bug in the resolver surfaces as a violation instead of a
silently wrong number. Used by the CLI (--check) and the test suite.
"""
from __future__ import annotations

from typing import List

from .evidence import CaseEvidence
from .temporal import Status, nonqualifying_reason


def check_case_evidence(ev: CaseEvidence) -> List[str]:
    v: List[str] = []
    cid, as_of = ev.request.case_id, ev.request.as_of
    for s in ev.scopes:
        if s.scope.case_id != cid:
            v.append(f"{cid}: scope {s.scope.scope_id} belongs to {s.scope.case_id}")
        if s.scope.eligible is False and s.scope.max_spend_usd is not None:
            v.append(f"{cid}: ineligible scope {s.scope.scope_id} has a cap")
        for d in s.deliveries:
            if d.delivery.delivery_date > as_of:
                v.append(f"{cid}: future delivery {d.delivery.delivery_id} used")
            o = d.outcome
            if o.reported_on and o.reported_on > as_of:
                v.append(f"{cid}: outcome {o.source_id} reported after as_of")
            if o.status is Status.CONFIRMED and (o.count is None or o.count < 0):
                v.append(f"{cid}: confirmed outcome without count {o.source_id}")
            if o.status is Status.PENDING and o.count is not None:
                v.append(f"{cid}: pending outcome carries a count {o.source_id}")
            if o.status is not Status.CONFIRMED and o.count is not None:
                v.append(f"{cid}: non-confirmed outcome has count {o.source_id}")
            if o.measurement_definition and nonqualifying_reason(o.measurement_definition):
                v.append(f"{cid}: non-qualifying record selected {o.source_id}")
            for res in (d.secondary, *d.other_secondary.values()):
                if res.reported_on and res.reported_on > as_of:
                    v.append(f"{cid}: secondary {res.source_id} reported after as_of")
                if res.status is Status.CONFIRMED:
                    if res.rate_pct is None or not (0 <= res.rate_pct <= 100):
                        v.append(f"{cid}: bad confirmed rate {res.source_id}")
                elif res.rate_pct is not None:
                    v.append(f"{cid}: non-confirmed secondary has a rate {res.source_id}")
            for seg in d.segments:
                if seg.reported_on > as_of:
                    v.append(f"{cid}: segment {seg.segment_report_id} after as_of")
        for lr in s.limits.values():
            if lr.active and (lr.active.reported_on > as_of or lr.active.effective_on > as_of):
                v.append(f"{cid}: limit {lr.active.limit_id} not in force at as_of")
            for lim in lr.scheduled:
                if not (lim.reported_on <= as_of < lim.effective_on):
                    v.append(f"{cid}: scheduled limit {lim.limit_id} misclassified")
            for lim in lr.superseded:
                if lr.active is None or lim.effective_on > lr.active.effective_on:
                    v.append(f"{cid}: superseded limit {lim.limit_id} newer than active")
    for c in ev.comparisons:
        if any(r.reported_on > as_of for r in c.rows):
            v.append(f"{cid}: comparison {c.comparison_id} reported after as_of")
    return v
