"""Typed P2.2 comparison results (analyzed historical comparisons only).

A ``ComparisonAnalysis`` describes one visible A/B comparison: its arms and
their observed metrics (P2.1 definitions), comparability checks, observed
differences, the claim level allowed by the P1.2 grade, a deterministic
finding sentence, limitations and evidence references. It never decides
eligibility or allocation.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import Optional, Tuple

from .metric_types import EvidenceRef, MetricValue

# Claim levels, fixed by the P1.2 grade (comparison specification §4). Modifiers can only lower a level:
# a missing arm -> no_comparison; unequal spend or an arm that cannot be combined -> at most descriptive_only
# (so an incomplete comparison stays settled_parts_only and a contaminated one raw_numbers_only).
CLAIM_BY_GRADE = {
    "reliable": "single_element_credit",
    "confounded": "as_tested_only",
    "treatment_unverified": "descriptive_only",
    "assignment_unverified": "descriptive_only",
    "incomplete": "settled_parts_only",
    "contaminated": "raw_numbers_only",
}
CLAIM_RANK = ("no_comparison", "raw_numbers_only", "settled_parts_only", "descriptive_only", "as_tested_only",
              "single_element_credit")


@dataclass(frozen=True)
class DeliveryResult:
    """One delivery of an arm, reported on its own (unpooled or contaminated arms)."""
    delivery_id: str
    ad_id: str
    scope_id: str
    delivery_date: _dt.date
    outside_roster_or_scope: bool
    spend: MetricValue
    qualifying_outcomes: MetricValue
    cost_per_outcome: MetricValue
    primary: MetricValue
    secondary_rate: MetricValue
    numerator: Optional[int]
    denominator: Optional[int]
    meets_limit: Optional[bool]        # exact settled rate against the limit; None while unsettled


@dataclass(frozen=True)
class ArmResult:
    arm_id: str
    role: str                          # control | treatment | unlabelled
    role_evidence: str                 # the sentence the role was read from ("" when unlabelled)
    delivery_ids: Tuple[str, ...]
    ad_ids: Tuple[str, ...]
    scope_ids: Tuple[str, ...]
    candidate_id: Optional[str]        # the P1.1 candidate with exactly these deliveries, if any
    combined: bool                     # arm-level figures reported (single delivery, or verified pooling)
    combine_reason: str                # single_delivery | pooling_verified | pooling_unverified | not_a_candidate
    spend: MetricValue
    qualifying_outcomes: MetricValue
    cost_per_outcome: MetricValue
    primary: MetricValue
    secondary_rate: MetricValue
    numerator: Optional[int]
    denominator: Optional[int]
    meets_limit: Optional[bool]
    deliveries: Tuple[DeliveryResult, ...]   # per-delivery breakdown (always present)
    cautions: Tuple[str, ...]          # reporting cautions only (small samples); never change the grade


@dataclass(frozen=True)
class Check:
    name: str
    result: str                        # pass | fail | unknown
    detail: str
    source_ids: Tuple[str, ...] = ()


@dataclass(frozen=True)
class CatalogFact:
    """What the catalog / playback evidence shows for an arm delivery. Never changes the grade."""
    arm_id: str
    ad_id: str
    cta: Optional[str]
    ad_copy: Optional[str]
    media_path: str
    played_window_ms: Optional[Tuple[int, int]]
    segment_ids: Tuple[str, ...]


@dataclass(frozen=True)
class ComparisonAnalysis:
    case_id: str
    comparison_id: str
    status: str                        # always "analyzed" (P2.2 has no proposed entries)
    grade: str                         # P1.2 causal_status, authoritative
    grade_reasons: Tuple[str, ...]
    claim_level: str
    claim_modifiers: Tuple[str, ...]   # reasons the claim level was lowered below the grade's level
    orientation: str                   # control_to_treatment | arm_01_to_arm_02 (unlabelled)
    reference_arm: str
    other_arm: str
    leading_arm: Optional[str]         # arm with more qualifying outcomes, when the advantage is supported
    arms: Tuple[ArmResult, ...]
    checks: Tuple[Check, ...]
    differences: Tuple[MetricValue, ...]   # observed differences: other minus reference arm, plus the leading
    #                                          arm's outcome advantage over the trailing arm (separately named)
    varied: Tuple[str, ...]
    held_fixed: Tuple[str, ...]
    unparsed_change_text: Tuple[str, ...]
    catalog: Tuple[CatalogFact, ...]
    sample_sizes: Tuple[Tuple[str, str], ...]
    cautions: Tuple[str, ...]
    limitations: Tuple[str, ...]
    unavailable_conclusions: Tuple[str, ...]
    finding: str
    evidence: Tuple[EvidenceRef, ...]

    def arm(self, arm_id: str) -> ArmResult:
        for a in self.arms:
            if a.arm_id == arm_id:
                return a
        raise KeyError(arm_id)

    def difference(self, name: str) -> MetricValue:
        for d in self.differences:
            if d.name == name:
                return d
        raise KeyError(name)


@dataclass(frozen=True)
class CaseComparisons:
    case_id: str
    objective: str
    as_of: _dt.date
    decision_deadline: _dt.date
    analyses: Tuple[ComparisonAnalysis, ...]
    hidden_after_cutoff: int           # comparisons with any row reported after as_of (never read)
