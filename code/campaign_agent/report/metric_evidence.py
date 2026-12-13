"""Evidence references (provenance) for P2.1 metrics.

References are built only from P0 ``CaseEvidence`` resolutions and the P1.1
candidate / P1.2 constraint objects: the records that P0 already selected,
superseded or excluded at ``as_of``. Nothing here re-reads report tables or
re-applies temporal rules, so there is one evidence interpretation.

Each ``EvidenceRef`` names the table explicitly (IDs in unit-test fixtures do
not follow the real ID prefixes) and the metric names it supports, so another
engineer can locate every input of every calculation.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Tuple

from ..dataset import _natural
from ..evidence import CaseEvidence, DeliveryEvidence
from ..allocation.candidates import Candidate
from .metric_types import EvidenceRef

TABLE_REQUEST = "marketing_requests"
TABLE_SCOPE = "case_scopes"
TABLE_DELIVERY = "delivery_report"
TABLE_OUTCOME = "outcome_reports"
TABLE_SECONDARY = "secondary_reports"
TABLE_LIMIT = "ad_limits"

# Roles: what the record does for the calculation.
USED = "used"                          # its value enters the metric
PENDING = "used_pending"               # the governing record says the value is still expected
SUPERSEDED = "superseded"              # an earlier visible record replaced by the governing one
EXCLUDED = "excluded_nonqualifying"    # visible but not a qualifying outcome count (P0 R1)
REQUEST = "request"                    # objective, cutoff, secondary limit, request value / incentive
SCOPE = "scope"                        # eligible placement of the candidate
LIMIT_ACTIVE = "limit_active"          # ad limit in force at as_of
LIMIT_SCHEDULED = "limit_scheduled"    # published, effective after as_of (never used as a value)
LIMIT_SUPERSEDED = "limit_superseded"


def delivery_index(ev: CaseEvidence) -> Dict[str, DeliveryEvidence]:
    return {d.delivery.delivery_id: d for d in ev._all_delivery_evidence()}


def candidate_refs(ev: CaseEvidence, c: Candidate, primary_names: Tuple[str, ...], secondary_name: str,
                   other_metrics: Iterable[str] = ()) -> List[EvidenceRef]:
    """References for one candidate's historical metrics."""
    devs = delivery_index(ev)
    req = ev.request
    money_metrics = tuple(n for n in primary_names if n != "max_confirmed_outcomes")
    out: List[EvidenceRef] = [
        EvidenceRef(req.case_id, TABLE_REQUEST, REQUEST, ("objective", "cutoff", secondary_name),
                    detail=f"objective {req.objective}; as_of {req.as_of}; deadline {req.decision_deadline}; "
                           f"{req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}%"),
        EvidenceRef(c.scope_id, TABLE_SCOPE, SCOPE, ("eligibility",),
                    detail=f"eligible scope; cap {c.scope_cap_usd if c.scope_cap_usd is not None else 'none'}"),
    ]
    for ob in c.observations:
        d = devs[ob.delivery_id]
        did = ob.delivery_id
        out.append(EvidenceRef(did, TABLE_DELIVERY, USED, ("spend_usd",) + money_metrics, did,
                               record_date=d.delivery.delivery_date,
                               detail=f"{c.ad_id} delivery on {d.delivery.delivery_date} spent ${ob.spend_usd}"))
        o = d.outcome
        if o.source_id:
            role = PENDING if o.count is None else USED
            out.append(EvidenceRef(o.source_id, TABLE_OUTCOME, role, ("qualifying_outcomes",) + primary_names, did,
                                   record_date=o.reported_on, settles_on=o.settles_on,
                                   detail=f"{o.event}: {o.count if o.count is not None else 'pending'} ({o.reason})"))
        for x in o.superseded_ids:
            out.append(EvidenceRef(x, TABLE_OUTCOME, SUPERSEDED, (), did, detail=f"replaced by {o.source_id}"))
        for x, why in o.excluded:
            out.append(EvidenceRef(x, TABLE_OUTCOME, EXCLUDED, (), did, detail=why))
        s = d.secondary
        if s.source_id:
            role = PENDING if s.numerator is None else USED
            out.append(EvidenceRef(s.source_id, TABLE_SECONDARY, role, (secondary_name,), did,
                                   record_date=s.reported_on, settles_on=s.settles_on,
                                   detail=f"{s.metric}: {s.numerator if s.numerator is not None else 'pending'} "
                                          f"of {s.denominator} over {s.window_days} days ({s.reason})"))
        for x in s.superseded_ids:
            out.append(EvidenceRef(x, TABLE_SECONDARY, SUPERSEDED, (), did, detail=f"replaced by {s.source_id}"))
        for m in other_metrics:
            r = d.other_secondary.get(m)
            if r is not None and r.source_id:
                out.append(EvidenceRef(r.source_id, TABLE_SECONDARY, PENDING if r.numerator is None else USED, (m,),
                                       did, record_date=r.reported_on, settles_on=r.settles_on,
                                       detail=f"{m}: {r.numerator} of {r.denominator} ({r.reason})"))
    lim = c.ad_limit
    if lim is not None:
        sev = next(s for s in ev.scopes if s.scope.scope_id == c.scope_id)
        res = sev.limits.get(c.ad_id)
        if res is not None and res.active is not None:
            a = res.active
            out.append(EvidenceRef(a.limit_id, TABLE_LIMIT, LIMIT_ACTIVE, ("ad_limit",), record_date=a.reported_on,
                                   effective_on=a.effective_on, detail=a.reason))
        for a in (res.scheduled if res else ()):
            out.append(EvidenceRef(a.limit_id, TABLE_LIMIT, LIMIT_SCHEDULED, (), record_date=a.reported_on,
                                   effective_on=a.effective_on, detail=a.reason))
        for a in (res.superseded if res else ()):
            out.append(EvidenceRef(a.limit_id, TABLE_LIMIT, LIMIT_SUPERSEDED, (), record_date=a.reported_on,
                                   effective_on=a.effective_on, detail=a.reason))
    return out


def add_support(refs: List[EvidenceRef], source_id: str, table: str, metric: str) -> List[EvidenceRef]:
    """Mark an existing reference as also supporting ``metric`` (or add a bare one)."""
    out, hit = [], False
    for r in refs:
        if r.source_id == source_id and r.table == table and r.role in (USED, REQUEST, LIMIT_ACTIVE):
            hit = True
            if metric not in r.supports:
                r = EvidenceRef(r.source_id, r.table, r.role, r.supports + (metric,), r.delivery_id, r.record_date,
                                r.effective_on, r.settles_on, r.detail)
        out.append(r)
    if not hit:
        out.append(EvidenceRef(source_id, table, USED, (metric,)))
    return out


def canonical(refs: Iterable[EvidenceRef]) -> Tuple[EvidenceRef, ...]:
    """Deterministic order and no duplicates."""
    seen = {}
    for r in refs:
        key = (r.table, r.source_id, r.role, r.delivery_id)
        if key in seen:
            prev = seen[key]
            r = EvidenceRef(prev.source_id, prev.table, prev.role,
                            tuple(dict.fromkeys(prev.supports + r.supports)), prev.delivery_id, prev.record_date,
                            prev.effective_on, prev.settles_on, prev.detail)
        seen[key] = r
    order = {TABLE_REQUEST: 0, TABLE_SCOPE: 1, TABLE_DELIVERY: 2, TABLE_OUTCOME: 3, TABLE_SECONDARY: 4, TABLE_LIMIT: 5}
    return tuple(sorted(seen.values(), key=lambda r: (order.get(r.table, 9), _natural(r.source_id), r.role,
                                                      r.delivery_id or "")))


def used_ids(refs: Iterable[EvidenceRef], metric: str) -> Tuple[str, ...]:
    return tuple(sorted({r.source_id for r in refs if metric in r.supports and r.role in (USED, PENDING)},
                        key=_natural))
