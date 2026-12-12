"""Historical evidence reconstruction for one case at its ``as_of`` date.

``build_case_evidence`` returns everything the later stages (metrics,
allocation, comparisons, creative) may use, already filtered and resolved by
the temporal rules. Every resolved value carries the source ID that produced
it. Records reported after ``as_of`` are never read for values; they only
appear as counts in ``hidden_after_cutoff`` fields.

This module does not compute cost per outcome, rank ads or allocate budget.
"""
from __future__ import annotations

import dataclasses
import datetime as _dt
import enum
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .dataset import Dataset
from .records import ABTestRow, Ad, AdLimit, Brief, Delivery, OutcomeReport, Request, Scope, VideoSegment
from .temporal import (
    LimitResolution, OutcomeResolution, SecondaryResolution, Status, resolve_limits, resolve_outcome,
    resolve_secondary, visible,
)

_REF_PATTERNS = {
    "delivery": re.compile(r"\bdelivery_\d+\b"),
    "ad": re.compile(r"\bad_\d+\b"),
    "scope": re.compile(r"\bscope_\d+\b"),
    "comparison": re.compile(r"\bab-test_\d+\b"),
}


@dataclass(frozen=True)
class FunnelRecord:
    report_id: str
    event: str
    count: Optional[int]
    reported_on: _dt.date
    measurement_definition: Optional[str]


@dataclass(frozen=True)
class DeliveryEvidence:
    delivery: Delivery
    ad: Optional[Ad]
    outcome: OutcomeResolution                    # request.success_event
    secondary: SecondaryResolution                # request.secondary_metric
    other_secondary: Dict[str, SecondaryResolution]  # other metrics on this delivery (dual constraints)
    funnel: Tuple[FunnelRecord, ...]              # latest visible funnel record per event (diagnostics)
    segments: Tuple[VideoSegment, ...]            # visible video segment reports
    comparison_arms: Tuple[Tuple[str, str], ...]  # (comparison_id, arm_id) the delivery is assigned to (visible)


@dataclass(frozen=True)
class ScopeEvidence:
    scope: Scope
    deliveries: Tuple[DeliveryEvidence, ...]      # delivery_date <= as_of
    future_deliveries: int                        # delivery_date > as_of (ignored)
    limits: Dict[str, LimitResolution]            # ad_id -> resolution (only ads with any limit row)

    @property
    def eligible(self) -> bool:
        return bool(self.scope.eligible)

    @property
    def cap_usd(self) -> Optional[float]:
        """Scope-level cap; None means no cap recorded (NOT zero)."""
        return self.scope.max_spend_usd


@dataclass(frozen=True)
class ComparisonEvidence:
    comparison_id: str
    reported_on: _dt.date
    arms: Dict[str, Tuple[str, ...]]              # arm_id -> delivery_ids
    rows: Tuple[ABTestRow, ...]
    pooled_arms: Tuple[str, ...]                  # arms with more than one delivery
    deliveries_outside_eligible_scopes: Tuple[str, ...]  # assignment/eligibility red flag


@dataclass(frozen=True)
class Reference:
    kind: str           # delivery|ad|scope|comparison
    ref_id: str
    status: str         # own_eligible|own_ineligible|other_case|peer|campaign_ad|peer_ad|unknown|not_visible|visible
    detail: str = ""


@dataclass(frozen=True)
class CaseEvidence:
    request: Request
    brief: Optional[Brief]
    scopes: Tuple[ScopeEvidence, ...]
    campaign_ads: Tuple[Ad, ...]
    peer_ads: Tuple[Ad, ...]
    peer_deliveries: Tuple[DeliveryEvidence, ...]   # visible deliveries of this campaign's peer ads
    comparisons: Tuple[ComparisonEvidence, ...]     # visible A/B comparisons touching case deliveries
    hidden_comparisons: int                         # comparisons reported after as_of
    references: Tuple[Reference, ...]               # IDs cited in the question text

    @property
    def as_of(self) -> _dt.date:
        return self.request.as_of

    def eligible_scopes(self) -> List[ScopeEvidence]:
        return [s for s in self.scopes if s.eligible]

    def visible_source_ids(self) -> set:
        """Every source ID that may legitimately be cited for this case at as_of."""
        ids = {self.request.case_id, self.request.campaign_id}
        ids.update(a.ad_id for a in self.campaign_ads + self.peer_ads)
        for d in self._all_delivery_evidence():
            ids.add(d.delivery.delivery_id)
            for res in (d.outcome, d.secondary, *d.other_secondary.values()):
                if res.source_id:
                    ids.add(res.source_id)
                ids.update(res.superseded_ids)
            ids.update(rid for rid, _ in d.outcome.excluded)
            ids.update(f.report_id for f in d.funnel)
            ids.update(s.segment_report_id for s in d.segments)
        for s in self.scopes:
            ids.add(s.scope.scope_id)
            for lr in s.limits.values():
                for lim in ((lr.active,) if lr.active else ()) + lr.superseded + lr.scheduled:
                    ids.add(lim.limit_id)
        for c in self.comparisons:
            ids.add(c.comparison_id)
        return ids

    def _all_delivery_evidence(self):
        for s in self.scopes:
            yield from s.deliveries
        yield from self.peer_deliveries

    def to_dict(self) -> dict:
        return _jsonable(self)


# --------------------------------------------------------------------------- builder
def _delivery_evidence(ds: Dataset, d: Delivery, req: Request) -> DeliveryEvidence:
    as_of = req.as_of
    outs = ds.outcomes_by_delivery.get(d.delivery_id, [])
    secs = ds.secondaries_by_delivery.get(d.delivery_id, [])
    outcome = resolve_outcome(outs, d.delivery_id, req.success_event, as_of)
    secondary = resolve_secondary(secs, d.delivery_id, req.secondary_metric, as_of)
    other_metrics = sorted({s.metric for s in secs if s.metric != req.secondary_metric and visible(s.reported_on, as_of)})
    other = {m: resolve_secondary(secs, d.delivery_id, m, as_of) for m in other_metrics}
    latest_funnel: Dict[str, OutcomeReport] = {}
    for r in outs:
        if r.stage == "funnel" and visible(r.reported_on, as_of):
            cur = latest_funnel.get(r.event)
            if cur is None or (r.reported_on, r.report_id) > (cur.reported_on, cur.report_id):
                latest_funnel[r.event] = r
    funnel = tuple(FunnelRecord(r.report_id, r.event, r.count, r.reported_on, r.measurement_definition)
                   for _, r in sorted(latest_funnel.items()))
    segs = tuple(s for s in ds.segments_by_delivery.get(d.delivery_id, []) if visible(s.reported_on, as_of))
    segs = tuple(sorted(segs, key=lambda s: (s.segment_start_ms, s.segment_report_id)))
    arms = tuple(sorted({(r.comparison_id, r.arm_id) for r in ds.ab_rows_by_delivery.get(d.delivery_id, [])
                         if visible(r.reported_on, as_of)}))
    return DeliveryEvidence(d, ds.ads.get(d.ad_id), outcome, secondary, other, funnel, segs, arms)


def build_case_evidence(ds: Dataset, case_id: str) -> CaseEvidence:
    if case_id not in ds.requests:
        raise KeyError(f"unknown case {case_id}")
    req = ds.requests[case_id]
    as_of = req.as_of
    scope_ev: List[ScopeEvidence] = []
    case_delivery_ids = set()
    eligible_delivery_ids = set()
    for sc in ds.scopes_by_case.get(case_id, []):
        dels = ds.deliveries_by_scope.get(sc.scope_id, [])
        vis = [d for d in dels if d.delivery_date <= as_of]
        devs = tuple(_delivery_evidence(ds, d, req) for d in sorted(vis, key=lambda d: (d.delivery_date, d.delivery_id)))
        case_delivery_ids.update(d.delivery_id for d in vis)
        if sc.eligible:
            eligible_delivery_ids.update(d.delivery_id for d in vis)
        limit_rows = ds.limits_by_scope.get(sc.scope_id, [])
        limits = {ad: resolve_limits(limit_rows, sc.scope_id, ad, as_of) for ad in sorted({l.ad_id for l in limit_rows})}
        scope_ev.append(ScopeEvidence(sc, devs, len(dels) - len(vis), limits))

    camp_ads = tuple(a for a in ds.ads_by_campaign.get(req.campaign_id, []) if a.ad_source == "campaign")
    peer_ads = tuple(a for a in ds.ads_by_campaign.get(req.campaign_id, []) if a.ad_source == "peer")
    peer_ad_ids = {a.ad_id for a in peer_ads}
    peer_devs = []
    for d in ds.deliveries.values():
        sc = ds.scopes.get(d.scope_id)
        if d.ad_id in peer_ad_ids and sc is not None and sc.is_peer and d.delivery_date <= as_of:
            peer_devs.append(_delivery_evidence(ds, d, req))

    comps, hidden_comps = [], 0
    comp_ids = sorted({r.comparison_id for did in case_delivery_ids for r in ds.ab_rows_by_delivery.get(did, [])})
    for cid in comp_ids:
        rows = tuple(ds.ab_rows_by_comparison[cid])
        if not all(visible(r.reported_on, as_of) for r in rows):
            hidden_comps += 1
            continue
        arms: Dict[str, List[str]] = {}
        for r in rows:
            arms.setdefault(r.arm_id, []).append(r.delivery_id)
        arms_t = {a: tuple(sorted(set(v))) for a, v in sorted(arms.items())}
        outside = tuple(sorted({did for v in arms_t.values() for did in v if did not in eligible_delivery_ids}))
        comps.append(ComparisonEvidence(cid, max(r.reported_on for r in rows), arms_t, rows,
                                        tuple(a for a, v in arms_t.items() if len(v) > 1), outside))

    refs = _resolve_references(ds, req, case_delivery_ids, eligible_delivery_ids)
    return CaseEvidence(req, ds.briefs.get(req.campaign_id), tuple(scope_ev), camp_ads, peer_ads,
                        tuple(sorted(peer_devs, key=lambda x: x.delivery.delivery_id)), tuple(comps),
                        hidden_comps, refs)


def _resolve_references(ds: Dataset, req: Request, case_dids: set, eligible_dids: set) -> Tuple[Reference, ...]:
    out: List[Reference] = []
    seen = set()
    for kind, rx in _REF_PATTERNS.items():
        for ref in rx.findall(req.question):
            if (kind, ref) in seen:
                continue
            seen.add((kind, ref))
            if kind == "delivery":
                d = ds.deliveries.get(ref)
                if d is None:
                    out.append(Reference(kind, ref, "unknown"))
                    continue
                sc = ds.scopes.get(d.scope_id)
                if d.delivery_date > req.as_of:
                    status = "not_visible"
                elif sc is None or sc.is_peer:
                    status = "peer"
                elif sc.case_id != req.case_id:
                    status = "other_case"
                else:
                    status = "own_eligible" if ref in eligible_dids else "own_ineligible"
                out.append(Reference(kind, ref, status, f"scope={d.scope_id} ad={d.ad_id}"))
            elif kind == "ad":
                a = ds.ads.get(ref)
                status = "unknown" if a is None else ("peer_ad" if a.ad_source == "peer" else "campaign_ad")
                if a is not None and a.campaign_id != req.campaign_id:
                    status = "other_campaign"
                out.append(Reference(kind, ref, status))
            elif kind == "scope":
                s = ds.scopes.get(ref)
                status = "unknown" if s is None else (
                    "peer" if s.is_peer else ("other_case" if s.case_id != req.case_id else
                                              ("own_eligible" if s.eligible else "own_ineligible")))
                out.append(Reference(kind, ref, status))
            else:
                rows = ds.ab_rows_by_comparison.get(ref, [])
                status = "unknown" if not rows else (
                    "visible" if all(r.reported_on <= req.as_of for r in rows) else "not_visible")
                out.append(Reference(kind, ref, status))
    return tuple(out)


# --------------------------------------------------------------------------- serialization
def _jsonable(obj):
    if dataclasses.is_dataclass(obj):
        d = {f.name: _jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
        if isinstance(obj, Brief):
            d.pop("body", None)  # keep dumps compact; body is on disk
        return d
    if isinstance(obj, enum.Enum):
        return obj.value
    if isinstance(obj, (_dt.date,)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    return obj
