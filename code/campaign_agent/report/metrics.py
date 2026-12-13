"""P2.1 deterministic decision metrics.

Input: P0 ``CaseEvidence`` and the P1.2 ``CaseConstraints`` (which carries the
P1.1 ``CandidateSet``). Output: one ``CandidateMetrics`` per P1.1 candidate.
No report table is re-read, no temporal rule is re-applied, no funding
decision is made, and the P1 objects are never mutated.

Formulas (metric specification §2-§3; q = qualifying outcomes, c = spend):

* spend_usd                 c = sum of comparable visible delivery spend (P1.1)
* qualifying_outcomes       q = sum of governing qualifying outcome counts (P1.1)
* cost_per_outcome          c / q; unavailable when q = 0 (never divides by zero)
* max_confirmed_outcomes    q
* net_value                 v * q - c with the request outcome value v, or
                            (k - i) * q - c with signed contribution k and
                            incentive i, only when D6 holds (supported,
                            effective at the cutoff, not double-counted)
* secondary rate            100 * n / d percent, with n and d always reported;
                            meets_limit is P1.2's exact-value decision

Rounding (D1): reported metrics half-even to 2 dp; projected booking net value
(financial boundary) with P1.1 round_half_up; thresholds use exact values.
Projections (D5) live only in ``projections``.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict
from decimal import Decimal
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from ..allocation.candidates import Candidate, ValueState as P1State, _jsonable
from ..allocation.constraints import CaseConstraints, ConstraintResult, Outcome, ValueTerm, evaluate
from ..allocation.numeric import money
from ..dataset import Dataset
from ..evidence import CaseEvidence, build_case_evidence
from . import metric_evidence as mev
from .metric_types import (Basis, CandidateMetrics, CaseMetrics, MetricStatus, MetricValue, Rounding,
                           SecondaryBound, SecondaryMetric, ValueState)
from .projection import project_bookings
from .rounding import reported

UNITS = {"cost_per_outcome": "USD", "max_confirmed_outcomes": "count", "net_value": "USD"}
FORMULAS = {
    "spend_usd": "sum(delivery_report.spend_usd) over comparable visible deliveries",
    "qualifying_outcomes": "sum(governing qualifying outcome count) over comparable visible deliveries",
    "cost_per_outcome": "spend_usd / qualifying_outcomes",
    "max_confirmed_outcomes": "qualifying_outcomes",
    "net_value_request": "outcome_value_usd * qualifying_outcomes - spend_usd",
    "net_value_contribution": "(contribution_per_outcome - incentive_per_outcome) * qualifying_outcomes - spend_usd",
    "secondary": "100 * numerator / denominator",
}

# D6 basis of a contribution amount relative to the per-outcome incentive, read only from explicit wording.
_GROSS = re.compile(r"\bbefore (?:the )?(?:per-order )?incentives?\b", re.I)
_NET = re.compile(r"\b(?:after|net of) (?:the )?(?:per-order )?incentives?\b"
                  r"|\balready (?:reflect|include)s?\b[^.]*\bincentives?\b", re.I)


def _frac(s: str) -> Fraction:
    return Fraction(s) if "/" in s else Fraction(Decimal(s))


def _pairs(**kw) -> Tuple[Tuple[str, str], ...]:
    out = []
    for k in sorted(kw):
        v = kw[k]
        if v is None:
            continue
        if isinstance(v, Fraction):
            v = str(v.numerator) if v.denominator == 1 else f"{v.numerator}/{v.denominator}"
        out.append((k, str(v)))
    return tuple(out)


def _mv(name, unit, status, state, reason, exact, rounding, formula, inputs=(), sources=(), detail="",
        reported_value=None) -> MetricValue:
    if exact is None:
        rep, rounding = None, Rounding.NONE
    elif reported_value is not None:
        rep = reported_value
    elif rounding is Rounding.INTEGER:
        rep = Decimal(int(exact))
    else:
        rep = reported(exact)
    return MetricValue(name, unit, Basis.HISTORICAL, status, state, reason, exact, rep, rounding, formula,
                       tuple(inputs), tuple(sources), (), (), detail)


def _results(cc: CaseConstraints, cid: str, constraint: str) -> List[ConstraintResult]:
    return [r for r in cc.decision(cid).results if r.constraint == constraint]


# ---------------------------------------------------------------- input integrity

def _input_problems(c: Candidate) -> Tuple[str, ...]:
    """Contradictory or malformed values in the candidate's governing records (reported, never repaired)."""
    out = []
    for o in c.observations:
        if o.spend_usd < 0:
            out.append(f"negative_spend:{o.delivery_id}")
        if o.outcome_count is not None and o.outcome_count < 0:
            out.append(f"negative_outcome_count:{o.outcome_source_id}")
        n, d = o.secondary_numerator, o.secondary_denominator
        if n is not None and n < 0 or d is not None and d < 0:
            out.append(f"negative_secondary_count:{o.secondary_source_id}")
        elif n is not None and d is not None and d > 0 and n > d:
            out.append(f"secondary_numerator_exceeds_denominator:{o.secondary_source_id}")
    return tuple(out)


# ---------------------------------------------------------------- historical primary metrics

def _state_status(s: P1State) -> Tuple[MetricStatus, ValueState]:
    return {P1State.MEASURED: (MetricStatus.CONFIRMED, ValueState.MEASURED),
            P1State.MEASURED_ZERO: (MetricStatus.CONFIRMED, ValueState.MEASURED_ZERO),
            P1State.PENDING: (MetricStatus.PENDING, ValueState.PENDING),
            P1State.UNAVAILABLE: (MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE)}[s]


def _outcome_reason(c: Candidate) -> str:
    o = c.outcome
    if o.state is P1State.UNAVAILABLE and o.reason == "unavailable":
        reasons = sorted({ob.outcome_reason for ob in c.observations if ob.outcome_state is P1State.UNAVAILABLE})
        return "+".join(reasons) or "unavailable"
    return o.reason


def _spend(c: Candidate, bad: Tuple[str, ...], src) -> MetricValue:
    f = FORMULAS["spend_usd"]
    if any(b.startswith("negative_spend") for b in bad):
        return _mv("spend_usd", "USD", MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE, "contradictory_input", None,
                   Rounding.NONE, f, sources=src, detail=";".join(bad))
    if c.spend_usd is None:
        return _mv("spend_usd", "USD", MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE, "non_comparable_observations",
                   None, Rounding.NONE, f, sources=src)
    state = ValueState.MEASURED_ZERO if c.spend_usd == 0 else ValueState.MEASURED
    return _mv("spend_usd", "USD", MetricStatus.CONFIRMED, state, state.value, Fraction(c.spend_usd),
               Rounding.EXACT_MONEY, f, _pairs(**{o.delivery_id: o.spend_usd for o in c.observations}), src,
               reported_value=c.spend_usd)


def _count(name: str, c: Candidate, bad: Tuple[str, ...], src) -> MetricValue:
    f = FORMULAS["qualifying_outcomes"] if name == "qualifying_outcomes" else FORMULAS["max_confirmed_outcomes"]
    o = c.outcome
    detail = f"settles {o.settles_on}" + (" (after the decision deadline)" if o.settles_after_deadline else "") \
        if o.state is P1State.PENDING else ""
    if any(b.startswith("negative_outcome") for b in bad):
        return _mv(name, "count", MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE, "contradictory_input", None,
                   Rounding.NONE, f, sources=src, detail=";".join(bad))
    status, state = _state_status(o.state)
    exact = Fraction(o.count) if o.state.settled else None
    inputs = _pairs(**{ob.outcome_source_id: ob.outcome_count for ob in c.observations
                       if ob.outcome_source_id and ob.outcome_count is not None})
    return _mv(name, "count", status, state, _outcome_reason(c), exact, Rounding.INTEGER, f, inputs, src, detail)


def _cpo(q: MetricValue, spend: MetricValue, src) -> MetricValue:
    f = FORMULAS["cost_per_outcome"]
    inputs = _pairs(spend_usd=spend.reported, qualifying_outcomes=q.reported)
    if spend.status is not MetricStatus.CONFIRMED and q.status is MetricStatus.CONFIRMED:
        return _mv("cost_per_outcome", "USD", spend.status, spend.value_state, spend.reason, None, Rounding.NONE, f,
                   inputs, src, spend.detail)
    if q.status is not MetricStatus.CONFIRMED:
        return _mv("cost_per_outcome", "USD", q.status, q.value_state, q.reason, None, Rounding.NONE, f, inputs, src,
                   q.detail)
    if q.exact == 0:
        return _mv("cost_per_outcome", "USD", MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE,
                   "zero_qualifying_outcomes", None, Rounding.NONE, f, inputs, src,
                   "settled qualifying outcomes are 0: the denominator is zero")
    exact = spend.exact / q.exact
    return _mv("cost_per_outcome", "USD", MetricStatus.CONFIRMED, ValueState.MEASURED, "measured", exact,
               Rounding.REPORTED_HALF_EVEN, f, inputs + _pairs(exact=exact), src)


# ---------------------------------------------------------------- D6 value terms

def value_basis(cc: CaseConstraints, ev: CaseEvidence, c: Candidate) -> Tuple[Optional[Fraction], str, tuple, tuple,
                                                                              str]:
    """Net value per outcome under D6: (amount or None, reason, inputs, sources, formula key)."""
    req = ev.request
    vt: Optional[ValueTerm] = next((v for v in cc.value_terms if v.candidate_id == c.candidate_id), None)
    results = _results(cc, c.candidate_id, "value_terms")
    if vt is None:
        reason = next((r.reason for r in results if r.outcome is Outcome.HOLD), "value_terms_missing")
        eff = dict(next((r.values for r in results), ())).get("effective_on")
        return None, reason, _pairs(effective_on=eff), (req.case_id,), "net_value_contribution"
    if len([v for v in cc.value_terms if v.candidate_id == c.candidate_id]) != 1:
        return None, "value_terms_conflict", (), vt.source_ids, "net_value_contribution"
    inc = Fraction(money(req.incentive_cost_usd) or 0)
    if vt.source == "request_outcome_value":
        v = Fraction(vt.value_per_outcome_usd)
        inputs = _pairs(outcome_value_usd=vt.value_per_outcome_usd, incentive_per_outcome=inc)
        if inc:
            # A request value and an incentive together: the request does not say whether v is net of it.
            return None, "incentive_basis_unstated", inputs, (req.case_id,), "net_value_request"
        return v, "request_outcome_value", inputs, (req.case_id,), "net_value_request"
    if vt.source == "limit_terms":
        text = next(s.limits[c.ad_id].active.reason for s in ev.scopes if s.scope.scope_id == c.scope_id)
        eff = c.ad_limit.effective_on if c.ad_limit else None
    else:  # question_terms
        rule = cc.question.of("contribution_terms")
        text = req.question
        eff = rule[0].get("date") if rule else None
    k = Fraction(vt.value_per_outcome_usd)
    gross, net = bool(_GROSS.search(text)), bool(_NET.search(text))
    inputs = _pairs(contribution_per_outcome=vt.value_per_outcome_usd, incentive_per_outcome=inc, effective_on=eff,
                    terms_source=vt.source,
                    incentive_basis="before_incentive" if gross and not net else
                    "net_of_incentive" if net and not gross else "contradictory" if gross else "unstated")
    sources = tuple(vt.source_ids) + ((req.case_id,) if vt.source == "limit_terms" else ())
    if eff is None or str(eff) > req.as_of.isoformat():
        return None, "value_terms_not_effective", inputs, sources, "net_value_contribution"
    if gross and net:
        return None, "incentive_basis_contradictory", inputs, sources, "net_value_contribution"
    if not inc:
        return k, "contribution_terms", inputs, sources, "net_value_contribution"
    if gross:
        return k - inc, "contribution_terms_less_incentive", inputs, sources, "net_value_contribution"
    if net:
        return k, "contribution_already_net_of_incentive", inputs, sources, "net_value_contribution"
    return None, "incentive_basis_unstated", inputs, sources, "net_value_contribution"


def _net_value(cc, ev, c, q: MetricValue, spend: MetricValue, per: Optional[Fraction], reason: str, vinputs,
               vsources, fkey, src) -> MetricValue:
    f = FORMULAS[fkey]
    sources = tuple(dict.fromkeys(tuple(src) + tuple(vsources)))
    if ev.request.objective != "net_value":
        return _mv("net_value", "USD", MetricStatus.NOT_APPLICABLE, ValueState.NOT_APPLICABLE,
                   "objective_not_net_value", None, Rounding.NONE, f)
    if per is None:
        return _mv("net_value", "USD", MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE, reason, None, Rounding.NONE,
                   f, vinputs, sources)
    inputs = vinputs + _pairs(net_value_per_outcome=per, qualifying_outcomes=q.reported, spend_usd=spend.reported)
    for m in (spend, q):
        if m.status is not MetricStatus.CONFIRMED:
            return _mv("net_value", "USD", m.status, m.value_state, m.reason, None, Rounding.NONE, f, inputs, sources,
                       m.detail)
    exact = per * q.exact - spend.exact
    why = "zero_qualifying_outcomes" if q.exact == 0 else reason
    return _mv("net_value", "USD", MetricStatus.CONFIRMED, ValueState.MEASURED, why, exact,
               Rounding.REPORTED_HALF_EVEN, f, inputs + _pairs(exact=exact), sources)


# ---------------------------------------------------------------- secondary

def _secondary_reason(c: Candidate) -> str:
    s = c.secondary
    if s.state is P1State.UNAVAILABLE and s.reason in ("unavailable", "zero_denominator"):
        obs = [o for o in c.observations if o.secondary_state is P1State.UNAVAILABLE] or list(c.observations)
        reasons = set()
        for o in obs:
            if o.secondary_reason == "zero_denominator":
                reasons.add("missing_denominator" if o.secondary_denominator is None else "zero_denominator")
            else:
                reasons.add(o.secondary_reason)
        return "+".join(sorted(reasons)) or s.reason
    return s.reason


def _secondary(cc: CaseConstraints, ev: CaseEvidence, c: Candidate, bad: Tuple[str, ...], src) -> SecondaryMetric:
    req, s = ev.request, c.secondary
    name = req.secondary_metric
    limit = money(req.secondary_limit_pct)
    th = _results(cc, c.candidate_id, "secondary_threshold")
    t = th[0] if th else None
    inputs = _pairs(numerator=s.numerator, denominator=s.denominator)
    bound = None
    meets: Optional[bool] = None
    meets_reason = t.reason if t else "no_p12_result"
    contradictory = any(b.startswith(("negative_secondary", "secondary_numerator_exceeds")) for b in bad)
    if contradictory:
        rate = _mv(name, "percent", MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE, "contradictory_input", None,
                   Rounding.NONE, FORMULAS["secondary"], inputs, src, ";".join(bad))
        meets_reason = f"contradictory_input (P1.2 said {meets_reason})"
        return SecondaryMetric(rate, s.numerator, s.denominator, s.window_days, req.secondary_operator, limit, None,
                               meets_reason, s.settles_on)
    status, state = _state_status(s.state)
    if s.state.settled:
        rate = _mv(name, "percent", status, state, state.value, s.rate_pct, Rounding.REPORTED_HALF_EVEN,
                   FORMULAS["secondary"], inputs + _pairs(exact=s.rate_pct), src)
        if t is not None and t.outcome in (Outcome.PASS, Outcome.FAIL):
            meets = t.outcome is Outcome.PASS
    else:
        detail = ""
        if s.state is P1State.PENDING:
            detail = f"Expected {s.settles_on}" + (" (after the decision deadline)" if s.settles_after_deadline else "")
        rate = _mv(name, "percent", status, state, _secondary_reason(c), None, Rounding.NONE, FORMULAS["secondary"],
                   inputs, src, detail)
        if t is not None and t.reason.startswith("secondary_worst_case"):
            vals = dict(t.values)
            best, worst = _frac(vals["best_pct"]), _frac(vals["worst_pct"])
            wc_src = tuple(t.source_ids) + (req.case_id,)

            def proj(nm, x):
                return MetricValue(nm, "percent", Basis.PROJECTED, MetricStatus.PROJECTED, ValueState.PROJECTED,
                                   "worst_case_bound", x, reported(x), Rounding.REPORTED_HALF_EVEN,
                                   "100 * (observed + unresolved) / cohort" if nm.endswith("worst") else
                                   "100 * observed / cohort", tuple(t.values), wc_src,
                                   ("every unresolved case in the request's reconciled cohort resolves adversely"
                                    if nm.endswith("worst") else "no unresolved case resolves adversely",),
                                   ("bound from the request text; the settled report is still pending",))
            meets = t.outcome is Outcome.PASS
            bound = SecondaryBound(proj(f"{name}_best", best), proj(f"{name}_worst", worst), meets, wc_src)
    return SecondaryMetric(rate, s.numerator, s.denominator, s.window_days, req.secondary_operator, limit, meets,
                           meets_reason, s.settles_on, bound)


def _other_secondary(cc: CaseConstraints, ev: CaseEvidence, c: Candidate) -> Tuple[Tuple[str, SecondaryMetric], ...]:
    out = []
    for r in _results(cc, c.candidate_id, "second_metric_gate"):
        vals = dict(r.values)
        m = vals.get("metric")
        if not m:
            continue
        num = int(vals["numerator"]) if "numerator" in vals else None
        den = int(vals["denominator"]) if "denominator" in vals else None
        f = FORMULAS["secondary"]
        if r.reason == "second_metric_pending":
            rate = _mv(m, "percent", MetricStatus.PENDING, ValueState.PENDING, "pending", None, Rounding.NONE, f,
                       (), r.source_ids)
            meets = None
        elif num is None or not den:
            rate = _mv(m, "percent", MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE, r.reason, None, Rounding.NONE,
                       f, (), r.source_ids)
            meets = None
        else:
            x = Fraction(100 * num, den)
            state = ValueState.MEASURED_ZERO if num == 0 else ValueState.MEASURED
            rate = _mv(m, "percent", MetricStatus.CONFIRMED, state, state.value, x, Rounding.REPORTED_HALF_EVEN, f,
                       _pairs(numerator=num, denominator=den, exact=x), r.source_ids)
            meets = r.outcome is Outcome.PASS
        out.append((m, SecondaryMetric(rate, num, den, (), "<=", Decimal(0), meets, r.reason, None)))
    return tuple(out)


# ---------------------------------------------------------------- entry points

def candidate_metrics(cc: CaseConstraints, ev: CaseEvidence, c: Candidate) -> CandidateMetrics:
    req = ev.request
    objective = req.objective
    bad = _input_problems(c)
    others = tuple(m for m, _ in _other_secondary(cc, ev, c))
    names = ("cost_per_outcome", "max_confirmed_outcomes") + (("net_value",) if objective == "net_value" else ())
    refs = mev.candidate_refs(ev, c, names, req.secondary_metric, others)
    deliveries = tuple(o.delivery_id for o in c.observations)
    outcome_src = tuple(o.outcome_source_id for o in c.observations if o.outcome_source_id)
    sec_src = tuple(o.secondary_source_id for o in c.observations if o.secondary_source_id)

    spend = _spend(c, bad, deliveries)
    q = _count("qualifying_outcomes", c, bad, outcome_src)
    maxo = _count("max_confirmed_outcomes", c, bad, outcome_src)
    cpo = _cpo(q, spend, deliveries + outcome_src)
    per, why, vin, vsrc, fkey = value_basis(cc, ev, c) if objective == "net_value" else \
        (None, "objective_not_net_value", (), (), "net_value_request")
    net = _net_value(cc, ev, c, q, spend, per, why, vin, vsrc, fkey, deliveries + outcome_src)
    historical = (cpo, maxo, net)
    primary = {"cost_per_outcome": cpo, "max_confirmed_outcomes": maxo, "net_value": net}[objective]
    for sid in vsrc:
        if sid == req.case_id:
            refs = mev.add_support(refs, sid, mev.TABLE_REQUEST, "net_value")
        else:
            refs = mev.add_support(refs, sid, mev.TABLE_LIMIT, "net_value")

    problem = next((m.reason for m in (spend, q) if m.reason == "contradictory_input"), None)
    projections = project_bookings(cc, c, per, why, objective, problem)
    for p in projections:
        for sid in p.source_ids:
            refs = mev.add_support(refs, sid, mev.TABLE_LIMIT, "projected_outcomes")
    flags = list(c.flags) + [f"invalid_input:{b}" for b in bad]
    vt = next((v for v in cc.value_terms if v.candidate_id == c.candidate_id), None)
    if per is not None and vt is not None and per != Fraction(vt.net_per_outcome_usd):
        # D6 basis differs from the P1.2 value term (P1.2 always subtracts the incentive); reported, not repaired.
        flags.append(f"value_term_differs_from_p12:{per}!={vt.net_per_outcome_usd}")
    devs = mev.delivery_index(ev)
    hidden_o = sum(devs[d].outcome.hidden_after_cutoff for d in deliveries)
    hidden_s = sum(devs[d].secondary.hidden_after_cutoff for d in deliveries)
    if hidden_o:
        flags.append(f"outcome_reports_after_cutoff_ignored:{hidden_o}")
    if hidden_s:
        flags.append(f"secondary_reports_after_cutoff_ignored:{hidden_s}")
    return CandidateMetrics(
        case_id=req.case_id, candidate_id=c.candidate_id, ad_id=c.ad_id, scope_id=c.scope_id, objective=objective,
        as_of=req.as_of, decision_deadline=req.decision_deadline, verdict=cc.decision(c.candidate_id).verdict.value,
        spend=spend, qualifying_outcomes=q, primary=primary, historical=historical,
        secondary=_secondary(cc, ev, c, bad, sec_src), other_secondary=_other_secondary(cc, ev, c),
        projections=projections, evidence=mev.canonical(refs), flags=tuple(flags))


def build_case_metrics(ev: CaseEvidence, cc: CaseConstraints) -> CaseMetrics:
    if ev.request.case_id != cc.case_id:
        raise ValueError(f"evidence {ev.request.case_id} does not match constraints {cc.case_id}")
    req = ev.request
    entries = tuple(candidate_metrics(cc, ev, c) for c in cc.candidates.candidates)
    case_refs = mev.canonical([mev.EvidenceRef(req.case_id, mev.TABLE_REQUEST, mev.REQUEST,
                                               ("objective", "budget", "cutoff"),
                                               detail=f"{req.objective}; budget ${req.budget_usd}; as_of {req.as_of}")])
    return CaseMetrics(req.case_id, req.objective, req.as_of, req.decision_deadline, req.secondary_metric, entries,
                       case_refs)


def compute_case_metrics(ds: Dataset, case_id: str) -> CaseMetrics:
    ev = build_case_evidence(ds, case_id)
    return build_case_metrics(ev, evaluate(ds, ev))


def to_dict(cm: CaseMetrics) -> dict:
    return _jsonable(asdict(cm))


def digest(cm: CaseMetrics) -> str:
    blob = json.dumps(to_dict(cm), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def contract_entry(e: CandidateMetrics) -> dict:
    """The entry in the published ``decision_metrics_json`` key names (a view; P2.6 owns final assembly).

    Values are Decimals (half-even, 2 dp) or None; ``qualifying_outcomes``, ``spend_usd`` and the secondary
    numerator and denominator are always included (discovery §2.1)."""
    p, s = e.primary, e.secondary
    return {
        "ad_variant_id": e.ad_id,
        "scope": {"scope_id": e.scope_id},
        "spend_usd": e.spend.reported,
        "qualifying_outcomes": int(e.qualifying_outcomes.exact) if e.qualifying_outcomes.exact is not None else None,
        "primary": {"name": p.name, "value": p.reported, "unit": p.unit, "status": p.status.contract},
        "secondary": {"name": s.rate.name, "value": s.rate.reported, "unit": "percent",
                      "status": s.rate.status.contract, "operator": s.operator, "limit": s.limit_pct,
                      "meets_limit": s.meets_limit, "numerator": s.numerator, "denominator": s.denominator},
    }
