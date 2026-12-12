"""A/B assignment reliability (P1.2, requirement 9).

A completed comparison may support a *causal* claim ("the new opening line
caused the lift") only when its assignment, treatment and results are all
verifiable at the cutoff. This module grades each visible comparison from the
recorded ``ab_tests`` text and the P0 evidence, using explicit phrase rules
taken from the dataset.

The grade never changes whether a candidate may be funded: each candidate's
own delivery history stays usable as historical performance (requirement 10).
It only controls whether an experiment may be credited for a specific change.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Tuple

from ..evidence import CaseEvidence, ComparisonEvidence
from ..temporal import Status

CONTAMINATION = re.compile(
    r"Refill delivery under the treatment label|never used the [\w-]+ assignment roster|automatic audience expansion|"
    r"cannot clear household overlap|contains repeat shoppers from the assigned panel|"
    r"No cross-list receipt or shopper key has been signed")
VERIFIED_ASSIGNMENT = re.compile(
    r"Eligibility was established before randomization\. Subjects were assigned to mutually exclusive arms|"
    r"drew its control group at random|received a randomized share|"
    r"independent post-flight roster reconciliation found one eligible assignment per subject|"
    r"assignment roster passed deduplication and no replacements joined it")
OPEN_CHECK = re.compile(r"still open at the booking cutoff")
POOLING_VERIFIED = re.compile(r"second treatment batch was preassigned on the same roster, with disjoint subjects|"
                              r"The assigned treatment has multiple deliveries|"
                              r"assignment roster passed deduplication and no replacements joined it")
TREATMENT_NEEDS_INSPECTION = re.compile(r"Use the (?:served )?ad catalog and (?:the delivery playback window|export) "
                                        r"to verify the treatment")
EXTRA_DIFFERENCE = re.compile(r"also reports a CTA difference|confirms a different advertised PDF edition and "
                              r"destination|changed in both [\w -]+ and ")
_CAPTION = re.compile(r"The caption opens with “([^”]*)”")
_BUTTON = re.compile(r"The button reads “([^”]*)”")
_NO_CTA = re.compile(r"The ad has no CTA label")
_ATTACHMENT = re.compile(r"The attachment changed|The product image changed")

CAUSAL_ORDER = ("contaminated", "incomplete", "confounded", "treatment_unverified", "assignment_unverified",
                "reliable")


@dataclass(frozen=True)
class ComparisonAssessment:
    comparison_id: str
    arms: Tuple[Tuple[str, Tuple[str, ...]], ...]     # (arm_id, delivery_ids)
    assignment: str            # verified | contaminated | unverified
    treatment: str             # single_change | multiple_changes | needs_inspection | unknown
    results: str              # settled | pending | unavailable
    pooled_arms: Tuple[str, ...]
    pooling: str               # not_pooled | verified | unverified
    outside_eligible: Tuple[str, ...]
    causal_status: str         # first applicable of CAUSAL_ORDER
    causal_credit_allowed: bool
    reasons: Tuple[str, ...]
    source_ids: Tuple[str, ...]


def _treatment(cmp: ComparisonEvidence) -> Tuple[str, List[str]]:
    texts = [r.changed_element for r in cmp.rows]
    reasons = []
    if any(EXTRA_DIFFERENCE.search(t) for t in texts):
        reasons.append("handoff_reports_additional_difference")
        return "multiple_changes", reasons
    if any(TREATMENT_NEEDS_INSPECTION.search(t) for t in texts):
        reasons.append("treatment_must_be_verified_from_catalog_or_playback")
        return "needs_inspection", reasons
    captions = {r.arm_id: _CAPTION.search(r.changed_element) for r in cmp.rows}
    buttons = {}
    for r in cmp.rows:
        m = _BUTTON.search(r.changed_element)
        buttons[r.arm_id] = m.group(1) if m else ("" if _NO_CTA.search(r.changed_element) else None)
    if all(captions.values()) and all(b is not None for b in buttons.values()):
        diffs = 0
        diffs += len({m.group(1) for m in captions.values()}) > 1
        diffs += len(set(buttons.values())) > 1
        diffs += any(_ATTACHMENT.search(t) for t in texts)
        if diffs > 1:
            reasons.append("caption_button_or_attachment_differ_together")
            return "multiple_changes", reasons
        if diffs == 1:
            return "single_change", reasons
    if any("before the original first sentence" in t for t in texts) and \
            any("retains the original first sentence" in t for t in texts):
        return "single_change", reasons
    if any(_ATTACHMENT.search(t) for t in texts):
        return "single_change", reasons
    reasons.append("treatment_not_described_by_a_known_template")
    return "unknown", reasons


def assess_comparison(ev: CaseEvidence, cmp: ComparisonEvidence) -> ComparisonAssessment:
    texts = [r.assignment_method for r in cmp.rows]
    reasons: List[str] = []
    if cmp.deliveries_outside_eligible_scopes:
        reasons.append("arm_includes_delivery_outside_eligible_scopes")
    if any(CONTAMINATION.search(t) for t in texts):
        reasons.append("assignment_text_reports_contamination")
    if reasons:
        assignment = "contaminated"
    elif all(VERIFIED_ASSIGNMENT.search(t) for t in texts):
        assignment = "verified"
    else:
        assignment = "unverified"
        reasons.append("assignment_not_verified_by_recorded_audit")

    treatment, t_reasons = _treatment(cmp)
    reasons += t_reasons

    devs = {d.delivery.delivery_id: d for d in ev._all_delivery_evidence()}
    states = []
    for r in cmp.rows:
        d = devs.get(r.delivery_id)
        if d is None:
            states.append(Status.UNAVAILABLE)
            continue
        states += [d.outcome.status, d.secondary.status]
    if any(OPEN_CHECK.search(t) for t in texts):
        reasons.append("assignment_or_outcome_check_open_at_cutoff")
    if Status.PENDING in states:
        results = "pending"
        reasons.append("arm_result_pending_at_cutoff")
    elif Status.UNAVAILABLE in states:
        results = "unavailable"
        reasons.append("arm_result_unavailable_at_cutoff")
    else:
        results = "settled"

    if cmp.pooled_arms:
        pooled_rows = [r.assignment_method for r in cmp.rows if r.arm_id in cmp.pooled_arms]
        pooling = "verified" if pooled_rows and all(POOLING_VERIFIED.search(t) for t in pooled_rows) \
            and assignment == "verified" else "unverified"
        if pooling == "unverified":
            reasons.append("pooled_arm_without_verified_shared_roster")
    else:
        pooling = "not_pooled"

    if assignment == "contaminated":
        status = "contaminated"
    elif results != "settled" or any(OPEN_CHECK.search(t) for t in texts):
        status = "incomplete"
    elif treatment == "multiple_changes":
        status = "confounded"
    elif treatment in ("needs_inspection", "unknown"):
        status = "treatment_unverified"
    elif assignment != "verified" or pooling == "unverified":
        status = "assignment_unverified"
    else:
        status = "reliable"
    arms = tuple(sorted((a, tuple(ids)) for a, ids in cmp.arms.items()))
    return ComparisonAssessment(
        comparison_id=cmp.comparison_id, arms=arms, assignment=assignment, treatment=treatment, results=results,
        pooled_arms=tuple(cmp.pooled_arms), pooling=pooling,
        outside_eligible=tuple(cmp.deliveries_outside_eligible_scopes), causal_status=status,
        causal_credit_allowed=status == "reliable", reasons=tuple(dict.fromkeys(reasons)),
        source_ids=(cmp.comparison_id,) + tuple(sorted({r.delivery_id for r in cmp.rows})),
    )


def assess_comparisons(ev: CaseEvidence) -> Tuple[ComparisonAssessment, ...]:
    return tuple(assess_comparison(ev, c) for c in ev.comparisons)


def by_delivery(assessments) -> Dict[str, Tuple[str, ...]]:
    out: Dict[str, List[str]] = {}
    for a in assessments:
        for _, ids in a.arms:
            for d in ids:
                out.setdefault(d, []).append(a.comparison_id)
    return {k: tuple(v) for k, v in out.items()}
