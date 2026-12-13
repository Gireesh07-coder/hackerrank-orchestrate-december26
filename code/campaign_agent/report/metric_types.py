"""Typed P2.1 metric results.

Every number the report layer emits is a ``MetricValue`` (or a
``SecondaryMetric``) that carries its exact value, its rounded reported
value, a status, a basis (historical actual or projected), the formula,
the inputs and the source IDs behind it. Nothing here computes a metric;
see ``metrics.py`` and ``projection.py``.

Status vocabulary (metric specification §1.1, contract plus one internal
value):

* CONFIRMED       settled by the cutoff (includes a measured zero)
* PENDING         still expected (a NULL count or numerator)
* UNAVAILABLE     no usable value at the cutoff (missing report, zero
                  denominator, cost per outcome with zero outcomes, missing
                  or not-yet-effective value terms, contradictory input)
* NOT_APPLICABLE  the metric does not apply to this request (internal only;
                  never written to the contract)
* PROJECTED       a forecast; only ever produced with ``Basis.PROJECTED``

``value_state`` keeps the finer evidence state apart: measured,
measured_zero, pending, unavailable, not_applicable, projected.
"""
from __future__ import annotations

import datetime as _dt
import enum
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Optional, Tuple

Pairs = Tuple[Tuple[str, str], ...]


class MetricStatus(str, enum.Enum):
    CONFIRMED = "confirmed"
    PENDING = "pending"
    UNAVAILABLE = "unavailable"
    NOT_APPLICABLE = "not_applicable"
    PROJECTED = "projected"

    @property
    def contract(self) -> Optional[str]:
        """Status string for ``decision_metrics_json`` (None: not reportable)."""
        return None if self is MetricStatus.NOT_APPLICABLE else self.value


class ValueState(str, enum.Enum):
    MEASURED = "measured"
    MEASURED_ZERO = "measured_zero"
    PENDING = "pending"
    UNAVAILABLE = "unavailable"
    NOT_APPLICABLE = "not_applicable"
    PROJECTED = "projected"


class Basis(str, enum.Enum):
    HISTORICAL = "historical_actual"   # observed evidence visible at as_of
    PROJECTED = "projected"            # forecast from historical evidence; never a confirmed outcome


class Rounding(str, enum.Enum):
    REPORTED_HALF_EVEN = "reported_half_even_2dp"      # D1: reported metrics
    FINANCIAL_HALF_UP = "financial_half_up_2dp"        # D1: financial boundary (P1.1 round_half_up)
    INTEGER = "integer"                                # counts are exact integers
    EXACT_MONEY = "exact_money"                        # summed source money, no rounding needed
    NONE = "none"                                      # no value


@dataclass(frozen=True)
class MetricValue:
    name: str
    unit: str                          # USD | count | percent
    basis: Basis
    status: MetricStatus
    value_state: ValueState
    reason: str                        # machine reason code (e.g. zero_outcomes, pending, value_terms_missing)
    exact: Optional[Fraction]          # unrounded; thresholds are decided on this
    reported: Optional[Decimal]        # rounded per ``rounding``; None whenever exact is None
    rounding: Rounding
    formula: str
    inputs: Pairs = ()                 # named inputs as strings (exact)
    source_ids: Tuple[str, ...] = ()
    assumptions: Tuple[str, ...] = ()  # projections only
    limitations: Tuple[str, ...] = ()  # projections only
    detail: str = ""


@dataclass(frozen=True)
class SecondaryBound:
    """Worst-case bound for a pending secondary (P1.2 worst-case result). Always projected."""
    best: MetricValue
    worst: MetricValue
    meets_limit_worst_case: bool
    source_ids: Tuple[str, ...]


@dataclass(frozen=True)
class SecondaryMetric:
    rate: MetricValue                  # percent = 100 * numerator / denominator
    numerator: Optional[int]           # None unless settled
    denominator: Optional[int]         # reported even while pending, when every report has one
    window_days: Tuple[int, ...]
    operator: str
    limit_pct: Decimal
    meets_limit: Optional[bool]        # from P1.2 (one decision); None when evidence cannot establish it
    meets_limit_reason: str            # the P1.2 reason code it was taken from
    settles_on: Optional[_dt.date]
    bound: Optional[SecondaryBound] = None


@dataclass(frozen=True)
class EvidenceRef:
    source_id: str
    table: str                         # delivery_report | outcome_reports | secondary_reports | ad_limits | ...
    role: str                          # used | superseded | excluded_nonqualifying | request | scope | ...
    supports: Tuple[str, ...]          # metric names this record supports
    delivery_id: Optional[str] = None
    record_date: Optional[_dt.date] = None   # reported_on (reports, limits) or delivery_date (deliveries)
    effective_on: Optional[_dt.date] = None  # ad limits only
    settles_on: Optional[_dt.date] = None
    detail: str = ""


@dataclass(frozen=True)
class BookingProjection:
    """Projected performance of one signed fixed-price booking (D5). Never overwrites history."""
    structure_kind: str                # indivisible_blocks | full_budget_alternatives
    price_usd: Decimal
    rule: str                          # projection rule as P1.2 parsed it from the request
    outcomes: MetricValue              # basis PROJECTED
    net_value: Optional[MetricValue]   # only for the net_value objective
    source_ids: Tuple[str, ...]


@dataclass(frozen=True)
class CandidateMetrics:
    case_id: str
    candidate_id: str
    ad_id: str
    scope_id: str
    objective: str
    as_of: _dt.date
    decision_deadline: _dt.date
    verdict: str                       # P1.2 verdict (context only; metrics never decide funding)
    spend: MetricValue                 # historical spend_usd
    qualifying_outcomes: MetricValue   # historical confirmed count (q)
    primary: MetricValue               # the objective's metric
    historical: Tuple[MetricValue, ...]  # cost_per_outcome, max_confirmed_outcomes, net_value (all historical)
    secondary: SecondaryMetric
    other_secondary: Tuple[Tuple[str, SecondaryMetric], ...]
    projections: Tuple[BookingProjection, ...]
    evidence: Tuple[EvidenceRef, ...]
    flags: Tuple[str, ...]

    def metric(self, name: str) -> MetricValue:
        for m in self.historical:
            if m.name == name:
                return m
        raise KeyError(name)


@dataclass(frozen=True)
class CaseMetrics:
    case_id: str
    objective: str
    as_of: _dt.date
    decision_deadline: _dt.date
    secondary_metric: str
    entries: Tuple[CandidateMetrics, ...]
    case_evidence: Tuple[EvidenceRef, ...]

    def entry(self, candidate_id: str) -> CandidateMetrics:
        for e in self.entries:
            if e.candidate_id == candidate_id:
                return e
        raise KeyError(candidate_id)
