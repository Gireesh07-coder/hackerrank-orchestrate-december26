"""Independent validation of P2.1 metrics.

The validator does not call ``metrics.py``, ``projection.py``,
``rounding.py``, P1.1 candidate aggregation or the P0 temporal resolvers.
It recomputes every checked value from the raw ``Dataset`` rows with its own
code:

* entry set: eligible case scopes x visible campaign-ad deliveries;
* visibility: ``reported_on <= as_of`` (``delivery_date`` for deliveries);
* supersession: the latest visible row by (reported_on, report_id);
* aggregation: comparable arm signatures only; pending before unavailable;
* rounding: Python's exact ``round(Fraction, 2)`` (half-even) for reported
  metrics and its own integer half-up for financial values;
* thresholds: exact ``Fraction`` comparison with the request limit;
* D6: the contribution amount must appear in the cited text, be effective
  by ``as_of`` and the incentive must be subtracted exactly when the text
  says the amount is before the incentive.

The one shared definition is P0's list of non-qualifying measurement
definitions (``temporal.nonqualifying_reason``): it is the published R1
rule, and re-typing it would only create a second copy to drift.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from ..dataset import Dataset
from ..temporal import nonqualifying_reason
from .metric_types import Basis, CandidateMetrics, CaseMetrics, MetricStatus, MetricValue, Rounding

_TABLES = {"marketing_requests": "requests", "case_scopes": "scopes", "delivery_report": "deliveries",
           "outcome_reports": "outcomes", "secondary_reports": "secondaries", "ad_limits": "limits"}
_BEFORE_INCENTIVE = re.compile(r"before (the )?(per-order )?incentive", re.I)
_NET_OF_INCENTIVE = re.compile(r"(after|net of) (the )?(per-order )?incentive|already (reflect|include)s?[^.]*incentive",
                               re.I)


@dataclass(frozen=True)
class MetricValidationReport:
    case_id: str
    ok: bool
    errors: Tuple[str, ...]
    checks: int


def _dec(x: float) -> Decimal:
    return Decimal(repr(x)) if isinstance(x, float) else Decimal(x)


def _num(s: str) -> Fraction:
    return Fraction(s) if "/" in s else Fraction(Decimal(s))


def _half_even(x: Fraction) -> Decimal:
    r = round(x, 2)                                   # Fraction.__round__: exact, ties to even
    return (Decimal(r.numerator) / Decimal(r.denominator)).quantize(Decimal("0.01"))


def _half_up(x: Fraction) -> Decimal:
    scaled = abs(x) * 100
    n = math.floor(scaled + Fraction(1, 2))
    out = (Decimal(n) / 100).quantize(Decimal("0.01"))
    return -out if x < 0 else out


class _V:
    def __init__(self, case_id: str):
        self.case_id, self.errors, self.checks = case_id, [], 0

    def eq(self, what: str, got, want):
        self.checks += 1
        if got != want:
            self.errors.append(f"{what}: got {got!r}, expected {want!r}")

    def true(self, what: str, cond: bool):
        self.checks += 1
        if not cond:
            self.errors.append(what)


# ---------------------------------------------------------------- raw recomputation

def _governing(rows, as_of):
    vis = [r for r in rows if r.reported_on <= as_of]
    return max(vis, key=lambda r: (r.reported_on, r.report_id)) if vis else None


def _raw_candidate(ds: Dataset, case_id: str, ad_id: str, scope_id: str) -> dict:
    req = ds.requests[case_id]
    as_of = req.as_of
    dels = [d for d in ds.deliveries_by_scope.get(scope_id, []) if d.ad_id == ad_id and d.delivery_date <= as_of]
    sigs = {did: frozenset((r.comparison_id, r.arm_id) for r in ds.ab_rows_by_delivery.get(did, [])
                           if r.reported_on <= as_of) for did in (d.delivery_id for d in dels)}
    comparable = len(set(sigs.values())) == 1
    outs, secs = {}, {}
    for d in dels:
        q_rows = [r for r in ds.outcomes_by_delivery.get(d.delivery_id, [])
                  if r.stage == "outcome" and r.event == req.success_event
                  and nonqualifying_reason(r.measurement_definition) is None]
        outs[d.delivery_id] = _governing(q_rows, as_of)
        s_rows = [r for r in ds.secondaries_by_delivery.get(d.delivery_id, []) if r.metric == req.secondary_metric]
        secs[d.delivery_id] = _governing(s_rows, as_of)

    def agg(gov: Dict[str, object], kind: str):
        if not comparable:
            return "unavailable", None, None
        vals = list(gov.values())
        if kind == "outcome":
            if any(g is not None and g.count is None for g in vals):
                return "pending", None, None
            if any(g is None for g in vals):
                return "unavailable", None, None
            return "confirmed", sum(g.count for g in vals), None
        if any(g is not None and g.numerator is None for g in vals):
            return "pending", None, None
        if any(g is None or not g.denominator for g in vals):
            return "unavailable", None, None
        return "confirmed", sum(g.numerator for g in vals), sum(g.denominator for g in vals)

    return dict(req=req, deliveries=dels, comparable=comparable, outcome_rows=outs, secondary_rows=secs,
                spend=sum((_dec(d.spend_usd) for d in dels), Decimal(0)) if comparable else None,
                outcome=agg(outs, "outcome"), secondary=agg(secs, "secondary"))


def _raw_entry_set(ds: Dataset, case_id: str) -> List[Tuple[str, str]]:
    req = ds.requests[case_id]
    camp = {a.ad_id for a in ds.ads_by_campaign.get(req.campaign_id, []) if a.ad_source == "campaign"}
    out = set()
    for sc in ds.scopes_by_case.get(case_id, []):
        if not sc.eligible:
            continue
        for d in ds.deliveries_by_scope.get(sc.scope_id, []):
            if d.delivery_date <= req.as_of and d.ad_id in camp:
                out.add((d.ad_id, sc.scope_id))
    return sorted(out)


# ---------------------------------------------------------------- checks

def _value_shape(v: _V, m: MetricValue, where: str, historical: bool):
    tag = f"{where}.{m.name}"
    v.true(f"{tag}: basis {m.basis} on a {'historical' if historical else 'projected'} field",
           m.basis is (Basis.HISTORICAL if historical else Basis.PROJECTED))
    if historical:
        v.true(f"{tag}: historical metric labelled projected", m.status is not MetricStatus.PROJECTED)
    else:
        v.true(f"{tag}: projection with status {m.status}",
               m.status in (MetricStatus.PROJECTED, MetricStatus.UNAVAILABLE))
        v.true(f"{tag}: projection without assumptions/limitations", bool(m.assumptions) and bool(m.limitations))
    has_value = m.status in (MetricStatus.CONFIRMED, MetricStatus.PROJECTED)
    v.true(f"{tag}: status {m.status.value} with value {m.exact}", (m.exact is not None) == has_value)
    v.true(f"{tag}: exact/reported mismatch in presence", (m.exact is None) == (m.reported is None))
    v.true(f"{tag}: empty reason or formula", bool(m.reason) and bool(m.formula))
    if m.exact is None:
        return
    if m.rounding is Rounding.REPORTED_HALF_EVEN:
        v.eq(f"{tag}: half-even reported value", m.reported, _half_even(m.exact))
    elif m.rounding is Rounding.FINANCIAL_HALF_UP:
        v.eq(f"{tag}: half-up financial value", m.reported, _half_up(m.exact))
    elif m.rounding is Rounding.INTEGER:
        v.true(f"{tag}: integer metric not integral", m.exact.denominator == 1)
        v.eq(f"{tag}: integer reported", m.reported, Decimal(int(m.exact)))
    elif m.rounding is Rounding.EXACT_MONEY:
        v.eq(f"{tag}: exact money reported", Fraction(m.reported), m.exact)
    else:
        v.errors.append(f"{tag}: value with rounding {m.rounding}")
    if m.status in (MetricStatus.CONFIRMED, MetricStatus.PENDING):
        v.true(f"{tag}: no source ids", bool(m.source_ids))


def _check_primary(v: _V, ds: Dataset, e: CandidateMetrics, raw: dict):
    where = e.candidate_id
    req = raw["req"]
    st, q, _ = raw["outcome"]
    v.eq(f"{where}: spend", e.spend.exact, None if raw["spend"] is None else Fraction(raw["spend"]))
    v.eq(f"{where}: outcome status", e.qualifying_outcomes.status.value, st)
    v.eq(f"{where}: qualifying outcomes", e.qualifying_outcomes.exact, None if q is None else Fraction(q))
    m = e.metric("max_confirmed_outcomes")
    v.eq(f"{where}: max_confirmed_outcomes", (m.status.value, m.exact), (st, None if q is None else Fraction(q)))
    cpo = e.metric("cost_per_outcome")
    if st == "confirmed" and q > 0 and raw["spend"] is not None:
        v.eq(f"{where}: cost_per_outcome", (cpo.status, cpo.exact),
             (MetricStatus.CONFIRMED, Fraction(raw["spend"]) / q))
    elif st == "confirmed" and q == 0:
        v.eq(f"{where}: zero-outcome CPO", (cpo.status, cpo.exact, cpo.reason),
             (MetricStatus.UNAVAILABLE, None, "zero_qualifying_outcomes"))
    else:
        v.eq(f"{where}: CPO status", (cpo.status.value, cpo.exact), (st, None))
    # governing outcome records cited for the count
    want = {r.report_id for r in raw["outcome_rows"].values() if r is not None}
    got = {r.source_id for r in e.evidence if r.table == "outcome_reports" and r.role in ("used", "used_pending")}
    v.eq(f"{where}: outcome records used", got, want)
    for r in raw["outcome_rows"].values():
        if r is not None:
            v.true(f"{where}: outcome {r.report_id} after cutoff", r.reported_on <= req.as_of)
    _check_net(v, ds, e, raw)


def _check_net(v: _V, ds: Dataset, e: CandidateMetrics, raw: dict):
    req, where = raw["req"], e.candidate_id
    net = e.metric("net_value")
    if req.objective != "net_value":
        v.eq(f"{where}: net_value applicability", net.status, MetricStatus.NOT_APPLICABLE)
        return
    st, q, _ = raw["outcome"]
    inp = dict(net.inputs)
    inc = Fraction(_dec(req.incentive_cost_usd)) if req.incentive_cost_usd else Fraction(0)
    per: Optional[Fraction] = None
    if req.outcome_value_usd is not None:
        if not inc:
            per = Fraction(_dec(req.outcome_value_usd))
    elif "contribution_per_outcome" in inp:
        k = _num(inp["contribution_per_outcome"])
        src = inp.get("terms_source")
        if src == "limit_terms":
            lid = next((s for s in net.source_ids if s in ds.limits), None)
            v.true(f"{where}: limit terms without a cited limit", lid is not None)
            text = ds.limits[lid].reason if lid else ""
            eff = ds.limits[lid].effective_on.isoformat() if lid else "9999"
            v.true(f"{where}: limit terms reported after cutoff", bool(lid) and ds.limits[lid].reported_on <= req.as_of)
        else:
            text, eff = req.question, inp.get("effective_on", "9999")
        amount = inp["contribution_per_outcome"]
        v.true(f"{where}: contribution ${amount} not in the cited text",
               re.search(r"\$" + re.escape(amount) + r"(?!\d)", text) is not None)
        v.eq(f"{where}: incentive input", _num(inp.get("incentive_per_outcome", "0")), inc)
        effective = eff <= req.as_of.isoformat()
        before, net_of = bool(_BEFORE_INCENTIVE.search(text)), bool(_NET_OF_INCENTIVE.search(text))
        if effective and not (before and net_of):
            if not inc:
                per = k
            elif before:
                per = k - inc
            elif net_of:
                per = k                                   # already net: subtracting again would double-count
        if not effective:
            v.eq(f"{where}: not-effective terms used", net.status, MetricStatus.UNAVAILABLE)
    if per is None:
        v.eq(f"{where}: net_value without D6-valid terms", (net.status, net.exact), (MetricStatus.UNAVAILABLE, None))
        return
    if st == "confirmed" and raw["spend"] is not None:
        v.eq(f"{where}: net_value", (net.status, net.exact),
             (MetricStatus.CONFIRMED, per * q - Fraction(raw["spend"])))
    else:
        v.eq(f"{where}: net_value status", (net.status.value, net.exact), (st, None))


def _check_secondary(v: _V, e: CandidateMetrics, raw: dict):
    req, where, s = raw["req"], e.candidate_id, e.secondary
    st, n, d = raw["secondary"]
    v.eq(f"{where}: secondary status", s.rate.status.value, st)
    v.eq(f"{where}: secondary name/operator/limit", (s.rate.name, s.operator, s.limit_pct),
         (req.secondary_metric, req.secondary_operator, _dec(req.secondary_limit_pct)))
    limit = Fraction(_dec(req.secondary_limit_pct))
    if st == "confirmed":
        rate = Fraction(100 * n, d)
        v.eq(f"{where}: numerator/denominator", (s.numerator, s.denominator), (n, d))
        v.eq(f"{where}: secondary rate", s.rate.exact, rate)
        ok = rate <= limit if req.secondary_operator == "<=" else rate >= limit
        v.eq(f"{where}: meets_limit on the unrounded rate", s.meets_limit, ok)
    else:
        v.eq(f"{where}: unsettled secondary value", s.rate.exact, None)
        if s.bound is None:
            v.eq(f"{where}: unsettled meets_limit", s.meets_limit, None)
        else:
            w = s.bound.worst.exact
            v.eq(f"{where}: worst-case meets_limit", s.meets_limit,
                 w <= limit if req.secondary_operator == "<=" else w >= limit)
            v.true(f"{where}: bound not projected", s.bound.worst.basis is Basis.PROJECTED
                   and s.bound.best.basis is Basis.PROJECTED)
    want = {r.report_id for r in raw["secondary_rows"].values() if r is not None}
    got = {r.source_id for r in e.evidence if r.table == "secondary_reports" and r.role in ("used", "used_pending")
           and req.secondary_metric in r.supports}
    v.eq(f"{where}: secondary records used", got, want)


def _check_projection(v: _V, ds: Dataset, e: CandidateMetrics, raw: dict):
    st, q, _ = raw["outcome"]
    for p in e.projections:
        where = f"{e.candidate_id}.projection"
        _value_shape(v, p.outcomes, where, historical=False)
        lid = next((s for s in p.source_ids if s in ds.limits), None)
        v.true(f"{where}: no signed limit cited", lid is not None)
        if lid:
            v.eq(f"{where}: signed price", p.price_usd, _dec(ds.limits[lid].max_spend_usd))
        if p.outcomes.status is MetricStatus.PROJECTED:
            v.true(f"{where}: projected without settled history", st == "confirmed")
            v.eq(f"{where}: projected outcomes", p.outcomes.exact,
                 Fraction(math.floor(Fraction(p.price_usd) * q / Fraction(raw["spend"]))))
        if p.net_value is not None:
            _value_shape(v, p.net_value, where, historical=False)
            if p.net_value.status is MetricStatus.PROJECTED:
                per = _num(dict(p.net_value.inputs)["net_value_per_outcome"])
                hist_per = dict(e.metric("net_value").inputs).get("net_value_per_outcome")
                v.eq(f"{where}: projection uses the historical net per outcome", per,
                     _num(hist_per) if hist_per else None)
                v.eq(f"{where}: projected net", p.net_value.exact, p.outcomes.exact * per - Fraction(p.price_usd))
    # historical values are never replaced by a projection
    v.eq(f"{e.candidate_id}: historical outcomes untouched by projection", e.qualifying_outcomes.exact,
         None if q is None else Fraction(q))


def _check_evidence(v: _V, ds: Dataset, e: CandidateMetrics, raw: dict):
    req, where = raw["req"], e.candidate_id
    v.true(f"{where}: incomplete identity",
           all((e.case_id, e.candidate_id, e.ad_id, e.scope_id, e.as_of, e.decision_deadline)))
    v.eq(f"{where}: cutoff", (e.as_of, e.decision_deadline), (req.as_of, req.decision_deadline))
    ids = {r.source_id for r in e.evidence}
    for r in e.evidence:
        v.true(f"{where}: ref {r.source_id} missing fields", bool(r.source_id and r.table and r.role))
        attr = _TABLES.get(r.table)
        v.true(f"{where}: ref {r.source_id} unknown table {r.table}", attr is not None)
        if attr is None:
            continue
        rec = getattr(ds, attr).get(r.source_id)
        v.true(f"{where}: ref {r.source_id} not found in {r.table}", rec is not None)
        if rec is None or r.role not in ("used", "used_pending"):
            continue
        if r.table == "delivery_report":
            v.true(f"{where}: delivery {r.source_id} after cutoff", rec.delivery_date <= req.as_of)
            v.eq(f"{where}: delivery {r.source_id} pair", (rec.ad_id, rec.scope_id), (e.ad_id, e.scope_id))
        elif r.table in ("outcome_reports", "secondary_reports"):
            v.true(f"{where}: {r.source_id} reported after cutoff", rec.reported_on <= req.as_of)
            v.eq(f"{where}: {r.source_id} record date", r.record_date, rec.reported_on)
            v.eq(f"{where}: {r.source_id} delivery", r.delivery_id, rec.delivery_id)
    want_dels = {d.delivery_id for d in raw["deliveries"]}
    got_dels = {r.source_id for r in e.evidence if r.table == "delivery_report" and r.role == "used"}
    v.eq(f"{where}: deliveries cited", got_dels, want_dels)
    metrics = [e.spend, e.qualifying_outcomes, e.secondary.rate] + list(e.historical)
    metrics += [p.outcomes for p in e.projections] + [p.net_value for p in e.projections if p.net_value]
    for m in metrics:
        for sid in m.source_ids:
            v.true(f"{where}.{m.name}: source {sid} has no evidence reference", sid in ids)


def validate_case_metrics(ds: Dataset, cm: CaseMetrics) -> MetricValidationReport:
    v = _V(cm.case_id)
    req = ds.requests[cm.case_id]
    v.eq("objective", cm.objective, req.objective)
    v.eq("entry set", sorted((e.ad_id, e.scope_id) for e in cm.entries), _raw_entry_set(ds, cm.case_id))
    for e in cm.entries:
        raw = _raw_candidate(ds, cm.case_id, e.ad_id, e.scope_id)
        if any(f.startswith("invalid_input:") for f in e.flags):
            # contradictory inputs: every affected metric must be withheld, never computed
            for m in (e.spend, e.qualifying_outcomes, e.secondary.rate):
                if m.reason == "contradictory_input":
                    v.true(f"{e.candidate_id}.{m.name}: contradictory input reported a value", m.exact is None)
            continue
        for m in (e.spend, e.qualifying_outcomes) + e.historical + (e.secondary.rate,):
            _value_shape(v, m, e.candidate_id, historical=True)
        v.eq(f"{e.candidate_id}: primary is the objective metric", e.primary.name, req.objective)
        _check_primary(v, ds, e, raw)
        _check_secondary(v, e, raw)
        _check_projection(v, ds, e, raw)
        _check_evidence(v, ds, e, raw)
    return MetricValidationReport(cm.case_id, not v.errors, tuple(v.errors), v.checks)
