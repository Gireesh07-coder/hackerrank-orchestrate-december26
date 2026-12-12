"""Typed, immutable records for every input source.

Dates are parsed strictly (YYYY-MM-DD) into ``datetime.date`` so that all
temporal comparisons are date comparisons, never string comparisons.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import Optional


class DataError(ValueError):
    """Raised when an input value violates the published schema."""


def parse_date(value: Optional[str], field: str, required: bool = True) -> Optional[_dt.date]:
    if value is None or value == "":
        if required:
            raise DataError(f"{field}: missing required date")
        return None
    if not isinstance(value, str) or len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise DataError(f"{field}: expected YYYY-MM-DD, got {value!r}")
    try:
        return _dt.date.fromisoformat(value)
    except ValueError as exc:  # pragma: no cover - message passthrough
        raise DataError(f"{field}: invalid date {value!r}") from exc


def parse_float(value, field: str, required: bool = True) -> Optional[float]:
    if value is None or value == "":
        if required:
            raise DataError(f"{field}: missing required number")
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise DataError(f"{field}: not a number: {value!r}") from exc


@dataclass(frozen=True)
class Request:
    case_id: str
    campaign_id: str
    question: str
    as_of: _dt.date
    decision_deadline: _dt.date
    budget_usd: float
    objective: str
    success_event: str
    outcome_value_usd: Optional[float]
    incentive_cost_usd: Optional[float]
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float
    is_sample: bool

    OBJECTIVES = ("cost_per_outcome", "net_value", "max_confirmed_outcomes")
    OPERATORS = ("<=", ">=")

    @classmethod
    def from_row(cls, row: dict, is_sample: bool) -> "Request":
        cid = row.get("case_id") or ""
        if not cid:
            raise DataError("request: missing case_id")
        req = cls(
            case_id=cid,
            campaign_id=row["campaign_id"],
            question=row["question"],
            as_of=parse_date(row["as_of"], f"{cid}.as_of"),
            decision_deadline=parse_date(row["decision_deadline"], f"{cid}.decision_deadline"),
            budget_usd=parse_float(row["budget_usd"], f"{cid}.budget_usd"),
            objective=row["objective"],
            success_event=row["success_event"],
            outcome_value_usd=parse_float(row.get("outcome_value_usd"), f"{cid}.outcome_value_usd", required=False),
            incentive_cost_usd=parse_float(row.get("incentive_cost_usd"), f"{cid}.incentive_cost_usd", required=False),
            secondary_metric=row["secondary_metric"],
            secondary_operator=row["secondary_operator"],
            secondary_limit_pct=parse_float(row["secondary_limit_pct"], f"{cid}.secondary_limit_pct"),
            is_sample=is_sample,
        )
        if req.objective not in cls.OBJECTIVES:
            raise DataError(f"{cid}: unknown objective {req.objective!r}")
        if req.secondary_operator not in cls.OPERATORS:
            raise DataError(f"{cid}: unknown operator {req.secondary_operator!r}")
        if req.decision_deadline < req.as_of:
            raise DataError(f"{cid}: decision_deadline precedes as_of")
        if req.budget_usd < 0:
            raise DataError(f"{cid}: negative budget")
        return req


@dataclass(frozen=True)
class Scope:
    scope_id: str
    case_id: Optional[str]
    country: str
    region: Optional[str]
    audience: str
    platform: str
    channel: str
    device: Optional[str]
    os: Optional[str]
    language: Optional[str]
    age_band: Optional[str]
    eligible: Optional[bool]
    max_spend_usd: Optional[float]  # None = no scope-level cap recorded

    @property
    def is_peer(self) -> bool:
        return self.case_id is None


@dataclass(frozen=True)
class Ad:
    ad_id: str
    campaign_id: str
    ad_copy: Optional[str]
    cta: Optional[str]
    media_path: str
    ad_source: str  # 'campaign' | 'peer'
    brand: str


@dataclass(frozen=True)
class Delivery:
    delivery_id: str
    scope_id: str
    delivery_date: _dt.date
    impressions: int
    clicks: int
    interactions: Optional[int]
    video_starts: Optional[int]
    spend_usd: float
    ad_id: str


@dataclass(frozen=True)
class OutcomeReport:
    report_id: str
    delivery_id: str
    event: str
    stage: str  # 'funnel' | 'outcome'
    count: Optional[int]  # None = pending
    reported_on: _dt.date
    settles_on: Optional[_dt.date]
    measurement_definition: Optional[str]


@dataclass(frozen=True)
class SecondaryReport:
    report_id: str
    delivery_id: str
    metric: str
    numerator: Optional[int]  # None = pending
    denominator: Optional[int]
    window_days: int
    reported_on: _dt.date
    settles_on: Optional[_dt.date]


@dataclass(frozen=True)
class AdLimit:
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: Optional[float]
    remaining_capacity: Optional[int]
    effective_on: _dt.date
    reported_on: _dt.date
    reason: str


@dataclass(frozen=True)
class ABTestRow:
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: _dt.date


@dataclass(frozen=True)
class VideoSegment:
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: Optional[int]
    reported_on: _dt.date


@dataclass(frozen=True)
class Brief:
    campaign_id: str
    brand_slug: str
    title: str
    path: str
    total_budget_usd: Optional[float]
    testing_allowance_usd: Optional[float]
    primary_metric: Optional[str]
    qualifying_outcome: Optional[str]
    decision_deadline_text: Optional[str]
    body: str
