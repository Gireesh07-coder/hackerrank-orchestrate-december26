"""P1.1 candidate generation.

A *candidate* is one (campaign ad, eligible scope) pair: the unit that can
receive money in ``allocations_json`` and the unit reported in
``decision_metrics_json``. Candidates are built only from P0
``CaseEvidence``, so every value is already cut off at ``as_of``.

Rules (approved engineering decisions):

* Q1 -- deliveries are aggregated only when they are *comparable*: same ad,
  same scope and the same experiment-arm signature (the same set of
  ``(comparison_id, arm_id)`` memberships, or none). Distinct A/B arms are
  never pooled. A candidate whose deliveries do not share one signature is
  marked ``non_comparable``: no aggregate value is produced (Q3: hold, keep
  the reason) and the per-delivery observations are kept intact.
* Q5 -- a NULL scope cap means "no scope-level cap"; an explicit 0 means
  blocked.
* Pending is never zero; zero is never pending. ``ValueState`` keeps
  MEASURED, MEASURED_ZERO, PENDING and UNAVAILABLE apart.
* No rounding happens here (Q4: rounding only at financial boundaries).

Nothing in this module decides whether a candidate is fundable. That is
P1.2 (gates and constraints).
"""
from __future__ import annotations

import datetime as _dt
import enum
import hashlib
import json
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from ..dataset import Dataset, _natural
from ..evidence import CaseEvidence, DeliveryEvidence, ScopeEvidence, build_case_evidence
from ..temporal import Status
from .numeric import money, percent

ArmSignature = Tuple[Tuple[str, str], ...]


class ValueState(str, enum.Enum):
    MEASURED = "measured"            # settled by the cutoff, non-zero
    MEASURED_ZERO = "measured_zero"  # settled by the cutoff, exactly zero
    PENDING = "pending"              # still expected (count or numerator NULL)
    UNAVAILABLE = "unavailable"      # no usable value at the cutoff

    @property
    def settled(self) -> bool:
        return self in (ValueState.MEASURED, ValueState.MEASURED_ZERO)


# ---------------------------------------------------------------- records

@dataclass(frozen=True)
class Provenance:
    source_id: str
    role: str        # delivery | outcome | outcome_superseded | outcome_excluded | secondary | ...
    delivery_id: Optional[str] = None
    note: str = ""


@dataclass(frozen=True)
class Observation:
    """One visible delivery of the candidate, exactly as P0 resolved it."""
    delivery_id: str
    delivery_date: _dt.date
    spend_usd: Decimal
    impressions: int
    clicks: int
    experiment_arms: ArmSignature
    outcome_state: ValueState
    outcome_count: Optional[int]
    outcome_source_id: Optional[str]
    outcome_reason: str
    outcome_settles_on: Optional[_dt.date]
    secondary_state: ValueState
    secondary_numerator: Optional[int]
    secondary_denominator: Optional[int]
    secondary_source_id: Optional[str]
    secondary_reason: str
    secondary_settles_on: Optional[_dt.date]
    secondary_window_days: Optional[int]


@dataclass(frozen=True)
class OutcomeAggregate:
    state: ValueState
    count: Optional[int]             # None unless settled
    reason: str
    pending_delivery_ids: Tuple[str, ...]
    unavailable_delivery_ids: Tuple[str, ...]
    settles_on: Optional[_dt.date]   # latest settle date among pending observations
    settles_after_deadline: bool


@dataclass(frozen=True)
class SecondaryAggregate:
    metric: str
    state: ValueState
    numerator: Optional[int]         # None unless settled
    denominator: Optional[int]       # summed when every observation reports one (even while pending)
    rate_pct: Optional[Fraction]     # exact 100*num/den, only when settled
    reason: str
    pending_delivery_ids: Tuple[str, ...]
    unavailable_delivery_ids: Tuple[str, ...]
    settles_on: Optional[_dt.date]
    settles_after_deadline: bool
    window_days: Tuple[int, ...]     # distinct review windows across observations


@dataclass(frozen=True)
class AdLimitSummary:
    active_limit_id: Optional[str]
    max_spend_usd: Optional[Decimal]     # None = no ad-level spend cap in force
    remaining_capacity: Optional[int]    # unit not dollars (investigation Q6); kept as reported
    effective_on: Optional[_dt.date]
    blocked: bool
    scheduled_limit_ids: Tuple[str, ...]
    superseded_limit_ids: Tuple[str, ...]


@dataclass(frozen=True)
class Candidate:
    case_id: str
    ad_id: str
    scope_id: str
    ad_source: str
    experiment_arms: ArmSignature        # union over observations (identity preserved)
    comparable: bool                     # all observations share one arm signature
    pooled: bool                         # more than one comparable observation aggregated
    observations: Tuple[Observation, ...]
    spend_usd: Optional[Decimal]         # None when non-comparable
    outcome: OutcomeAggregate
    secondary: SecondaryAggregate
    scope_cap_usd: Optional[Decimal]     # None = uncapped (Q5)
    scope_blocked: bool                  # explicit cap of 0 (Q5)
    ad_limit: Optional[AdLimitSummary]   # None = no limit row ever visible for this pair
    provenance: Tuple[Provenance, ...]
    flags: Tuple[str, ...]

    @property
    def candidate_id(self) -> str:
        return f"{self.ad_id}@{self.scope_id}"

    @property
    def source_ids(self) -> Tuple[str, ...]:
        return tuple(sorted({p.source_id for p in self.provenance}, key=_natural))


@dataclass(frozen=True)
class ExcludedPair:
    """A delivered (ad, scope) pair of the case that can never be a candidate."""
    ad_id: str
    scope_id: str
    reason: str                          # scope_ineligible | not_campaign_ad | unknown_ad
    delivery_ids: Tuple[str, ...]


@dataclass(frozen=True)
class CandidateSet:
    case_id: str
    objective: str
    success_event: str
    secondary_metric: str
    as_of: _dt.date
    decision_deadline: _dt.date
    budget_usd: Decimal
    candidates: Tuple[Candidate, ...]
    excluded: Tuple[ExcludedPair, ...]

    def by_id(self) -> Dict[str, Candidate]:
        return {c.candidate_id: c for c in self.candidates}

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))

    def digest(self) -> str:
        blob = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- building

def _state(status: Status, value: Optional[int]) -> ValueState:
    if status is Status.PENDING:
        return ValueState.PENDING
    if status is Status.UNAVAILABLE:
        return ValueState.UNAVAILABLE
    if value is None:  # defensive: CONFIRMED must carry a value
        return ValueState.UNAVAILABLE
    return ValueState.MEASURED_ZERO if value == 0 else ValueState.MEASURED


def _observation(d: DeliveryEvidence) -> Observation:
    o, s = d.outcome, d.secondary
    return Observation(
        delivery_id=d.delivery.delivery_id,
        delivery_date=d.delivery.delivery_date,
        spend_usd=money(d.delivery.spend_usd),
        impressions=d.delivery.impressions,
        clicks=d.delivery.clicks,
        experiment_arms=tuple(sorted(d.comparison_arms)),
        outcome_state=_state(o.status, o.count),
        outcome_count=o.count,
        outcome_source_id=o.source_id,
        outcome_reason=o.reason,
        outcome_settles_on=o.settles_on,
        secondary_state=_state(s.status, s.numerator),
        secondary_numerator=s.numerator,
        secondary_denominator=s.denominator,
        secondary_source_id=s.source_id,
        secondary_reason=s.reason,
        secondary_settles_on=s.settles_on,
        secondary_window_days=s.window_days,
    )


def _latest(dates) -> Optional[_dt.date]:
    dates = [x for x in dates if x is not None]
    return max(dates) if dates else None


def _after(settles_on: Optional[_dt.date], deadline: _dt.date) -> bool:
    # A pending value with no settle date cannot be shown to settle in time.
    return settles_on is None or settles_on > deadline


def _aggregate_outcome(obs: Tuple[Observation, ...], comparable: bool, deadline: _dt.date) -> OutcomeAggregate:
    pending = tuple(o.delivery_id for o in obs if o.outcome_state is ValueState.PENDING)
    unavail = tuple(o.delivery_id for o in obs if o.outcome_state is ValueState.UNAVAILABLE)
    settle = _latest(o.outcome_settles_on for o in obs if o.outcome_state is ValueState.PENDING)
    after = any(_after(o.outcome_settles_on, deadline) for o in obs if o.outcome_state is ValueState.PENDING)
    if not comparable:
        return OutcomeAggregate(ValueState.UNAVAILABLE, None, "non_comparable_observations", pending, unavail, settle, after)
    if pending:
        return OutcomeAggregate(ValueState.PENDING, None, "pending", pending, unavail, settle, after)
    if unavail:
        return OutcomeAggregate(ValueState.UNAVAILABLE, None, "unavailable", pending, unavail, None, False)
    total = sum(o.outcome_count for o in obs)
    state = ValueState.MEASURED_ZERO if total == 0 else ValueState.MEASURED
    return OutcomeAggregate(state, total, "measured_zero" if total == 0 else "measured", (), (), None, False)


def _aggregate_secondary(obs: Tuple[Observation, ...], comparable: bool, metric: str,
                         deadline: _dt.date) -> SecondaryAggregate:
    pending = tuple(o.delivery_id for o in obs if o.secondary_state is ValueState.PENDING)
    unavail = tuple(o.delivery_id for o in obs if o.secondary_state is ValueState.UNAVAILABLE)
    settle = _latest(o.secondary_settles_on for o in obs if o.secondary_state is ValueState.PENDING)
    after = any(_after(o.secondary_settles_on, deadline) for o in obs if o.secondary_state is ValueState.PENDING)
    windows = tuple(sorted({o.secondary_window_days for o in obs if o.secondary_window_days is not None}))
    dens = [o.secondary_denominator for o in obs]
    den = sum(dens) if dens and all(x is not None for x in dens) else None
    if not comparable:
        return SecondaryAggregate(metric, ValueState.UNAVAILABLE, None, None, None, "non_comparable_observations",
                                  pending, unavail, settle, after, windows)
    if pending:
        return SecondaryAggregate(metric, ValueState.PENDING, None, den, None, "pending",
                                  pending, unavail, settle, after, windows)
    if unavail:
        return SecondaryAggregate(metric, ValueState.UNAVAILABLE, None, None, None, "unavailable",
                                  pending, unavail, None, False, windows)
    num = sum(o.secondary_numerator for o in obs)
    if not den:
        return SecondaryAggregate(metric, ValueState.UNAVAILABLE, None, den, None, "zero_denominator",
                                  (), (), None, False, windows)
    state = ValueState.MEASURED_ZERO if num == 0 else ValueState.MEASURED
    return SecondaryAggregate(metric, state, num, den, percent(num, den), state.value, (), (), None, False, windows)


def _limit_summary(sev: ScopeEvidence, ad_id: str) -> Optional[AdLimitSummary]:
    lr = sev.limits.get(ad_id)
    if lr is None:
        return None
    a = lr.active
    return AdLimitSummary(
        active_limit_id=a.limit_id if a else None,
        max_spend_usd=money(a.max_spend_usd) if a else None,
        remaining_capacity=a.remaining_capacity if a else None,
        effective_on=a.effective_on if a else None,
        blocked=lr.blocked,
        scheduled_limit_ids=tuple(l.limit_id for l in lr.scheduled),
        superseded_limit_ids=tuple(l.limit_id for l in lr.superseded),
    )


def _provenance(devs: List[DeliveryEvidence], limit: Optional[AdLimitSummary]) -> Tuple[Provenance, ...]:
    out: List[Provenance] = []
    for d in devs:
        did = d.delivery.delivery_id
        out.append(Provenance(did, "delivery", did))
        o, s = d.outcome, d.secondary
        if o.source_id:
            out.append(Provenance(o.source_id, "outcome", did, o.reason))
        out += [Provenance(x, "outcome_superseded", did) for x in o.superseded_ids]
        out += [Provenance(x, "outcome_excluded", did, why) for x, why in o.excluded]
        if s.source_id:
            out.append(Provenance(s.source_id, "secondary", did, s.reason))
        out += [Provenance(x, "secondary_superseded", did) for x in s.superseded_ids]
        out += [Provenance(cid, "comparison", did, arm) for cid, arm in d.comparison_arms]
    if limit:
        if limit.active_limit_id:
            out.append(Provenance(limit.active_limit_id, "limit_active"))
        out += [Provenance(x, "limit_scheduled") for x in limit.scheduled_limit_ids]
        out += [Provenance(x, "limit_superseded") for x in limit.superseded_limit_ids]
    return tuple(out)


def _flags(c_obs, comparable, outcome, secondary, cap, scope_blocked, limit) -> Tuple[str, ...]:
    f = []
    if len(c_obs) > 1 and comparable:
        f.append("pooled_same_arm" if c_obs[0].experiment_arms else "pooled_same_variant")
    if not comparable:
        f.append("non_comparable_observations")
    if any(o.experiment_arms for o in c_obs):
        f.append("experiment_arm")
    if cap is None:
        f.append("uncapped_scope")
    if scope_blocked:
        f.append("scope_cap_zero")
    if limit is not None:
        if limit.blocked:
            f.append("ad_limit_blocked")
        if limit.scheduled_limit_ids:
            f.append("ad_limit_change_scheduled")
        if limit.active_limit_id is None:
            f.append("ad_limit_not_yet_effective")
    if outcome.state is ValueState.PENDING and outcome.settles_after_deadline:
        f.append("outcome_settles_after_deadline")
    if secondary.state is ValueState.PENDING and secondary.settles_after_deadline:
        f.append("secondary_settles_after_deadline")
    if len(secondary.window_days) > 1:
        f.append("mixed_secondary_windows")
    return tuple(f)


def build_candidates(ev: CaseEvidence) -> CandidateSet:
    req = ev.request
    camp_ids = {a.ad_id for a in ev.campaign_ads}
    candidates: List[Candidate] = []
    excluded: List[ExcludedPair] = []
    for sev in sorted(ev.scopes, key=lambda s: _natural(s.scope.scope_id)):
        groups: Dict[str, List[DeliveryEvidence]] = {}
        for d in sev.deliveries:
            groups.setdefault(d.delivery.ad_id, []).append(d)
        for ad_id in sorted(groups, key=_natural):
            devs = sorted(groups[ad_id], key=lambda d: _natural(d.delivery.delivery_id))
            dids = tuple(d.delivery.delivery_id for d in devs)
            ad = devs[0].ad
            if not sev.eligible:
                excluded.append(ExcludedPair(ad_id, sev.scope.scope_id, "scope_ineligible", dids))
                continue
            if ad is None:
                excluded.append(ExcludedPair(ad_id, sev.scope.scope_id, "unknown_ad", dids))
                continue
            if ad.ad_source != "campaign" or ad_id not in camp_ids:
                excluded.append(ExcludedPair(ad_id, sev.scope.scope_id, "not_campaign_ad", dids))
                continue
            obs = tuple(_observation(d) for d in devs)
            comparable = len({o.experiment_arms for o in obs}) == 1
            outcome = _aggregate_outcome(obs, comparable, req.decision_deadline)
            secondary = _aggregate_secondary(obs, comparable, req.secondary_metric, req.decision_deadline)
            cap = money(sev.cap_usd)
            scope_blocked = cap is not None and cap == 0
            limit = _limit_summary(sev, ad_id)
            arms = tuple(sorted({a for o in obs for a in o.experiment_arms}))
            candidates.append(Candidate(
                case_id=req.case_id, ad_id=ad_id, scope_id=sev.scope.scope_id, ad_source=ad.ad_source,
                experiment_arms=arms, comparable=comparable, pooled=comparable and len(obs) > 1,
                observations=obs,
                spend_usd=sum((o.spend_usd for o in obs), Decimal(0)) if comparable else None,
                outcome=outcome, secondary=secondary,
                scope_cap_usd=cap, scope_blocked=scope_blocked, ad_limit=limit,
                provenance=_provenance(devs, limit),
                flags=_flags(obs, comparable, outcome, secondary, cap, scope_blocked, limit),
            ))
    return CandidateSet(
        case_id=req.case_id, objective=req.objective, success_event=req.success_event,
        secondary_metric=req.secondary_metric, as_of=req.as_of, decision_deadline=req.decision_deadline,
        budget_usd=money(req.budget_usd), candidates=tuple(candidates), excluded=tuple(excluded),
    )


def generate_candidates(ds: Dataset, case_id: str) -> CandidateSet:
    return build_candidates(build_case_evidence(ds, case_id))


def _jsonable(obj):
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, enum.Enum):
        return obj.value
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, Fraction):
        return f"{obj.numerator}/{obj.denominator}"
    if isinstance(obj, (_dt.date,)):
        return obj.isoformat()
    return obj
