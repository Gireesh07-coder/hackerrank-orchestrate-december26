"""P2.2 deterministic A/B comparison engine (analyzed historical comparisons only).

Inputs, all read-only: P0 ``CaseEvidence`` (comparison rows, arms, delivery
evidence), the P1.2 ``CaseConstraints`` (whose ``experiments`` hold the
authoritative reliability grade) and the P2.1 ``CaseMetrics`` (arm figures).
Nothing here feeds P1.2 eligibility or P1.3 allocation, and the P1.2 grade is
never changed: the claim level can only be lowered from the grade's level
(missing arm -> no_comparison; unequal spend or an arm that cannot be combined
-> at most descriptive_only), never raised.

Approved decisions (P2.2 review):
* Q2  analyzed comparisons only; proposed tests belong to P2.4.
* Q3  one deterministic finding sentence per comparison; causal verbs only
      for a reliable grade (and none are generated even then).
* Q4  roles only from explicit text; otherwise "unlabelled", oriented
      arm_01 -> arm_02, never inferred from order.
* Q5  treatment_unverified: catalog and played-window facts reported, grade kept.
* Q6  unequal arm spend: equal_spend check fails, outcome-count lift is
      suppressed, per-arm CPO kept, finding descriptive only.
* Q7  small samples (q < 20, d < 30) are reporting cautions only.
* Q8  arm primaries use the request objective and the arm candidate's D6
      terms; arms without a candidate report net value as unavailable.
No p-values, confidence intervals or significance claims are produced.

Revision decisions (P2.2 review):
* The stored lift stays other arm versus reference arm (treatment versus
  control). The finding also states the leading arm's outcome advantage over
  the trailing arm (``leading_arm_outcome_advantage_pct``), naming both arms,
  and adds the stored lift when the reference arm leads.
* Held-fixed items are parsed from the record as written ("delivery dates" is
  kept where the record lists it).
* Unverified pooling withholds arm totals and differences; it caps the claim
  level at descriptive_only and so never lowers an incomplete comparison.
  Each delivery is reported on its own, with its settled figures.
* Where the test record defers to the ad catalog and playback window, the
  varied elements are read from those records (CTA label, media file, ad copy,
  played window), replacing "presentation (not verified)". The grade is kept.
* Money in findings is written with two decimals.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict
from decimal import Decimal
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Tuple

from ..allocation.candidates import _jsonable
from ..allocation.constraints import CaseConstraints
from ..allocation.experiments import CONTAMINATION, ComparisonAssessment
from ..allocation.numeric import money
from ..dataset import _natural
from ..evidence import CaseEvidence, ComparisonEvidence, DeliveryEvidence
from ..temporal import Status
from . import metric_evidence as mev
from .comparison_types import (CLAIM_BY_GRADE, CLAIM_RANK, ArmResult, CaseComparisons, CatalogFact, Check,
                               ComparisonAnalysis, DeliveryResult)
from .metric_types import Basis, CandidateMetrics, CaseMetrics, EvidenceRef, MetricStatus, MetricValue, Rounding, ValueState
from .rounding import display, reported

SMALL_OUTCOMES = 20      # reporting caution only (Q7)
SMALL_DENOMINATOR = 30   # reporting caution only (Q7)
BANNED_CAUSAL = re.compile(r"\b(?:caus(?:e|ed|es|ing)|dr(?:ove|ive|ives|iven|iving)|prov(?:e|ed|es|en|ing))\b", re.I)

TABLE_AB = "ab_tests"
TABLE_ADS = "ads"
TABLE_SEGMENTS = "video_segment_metrics"

# ---------------------------------------------------------------- text templates (from the dataset)

_ROLE = re.compile(r"This is the [^.“”]*?\b(control|treatment)\b[^.]*\.")
_INCUMBENT = re.compile(r"The incumbent retains the original first sentence\.")
_ADDS = re.compile(r"The caption adds “[^”]*” before the original first sentence\.")
_CAPTION = re.compile(r"The caption opens with “([^”]*)”")
_BUTTON = re.compile(r"The button reads “([^”]*)”\.?")
_NO_CTA = re.compile(r"The ad has no CTA label\.?")

# (pattern, phrases) for sentences that state what changed; phrases may use match groups.
_VARIED = (
    (re.compile(r"The attachment changed from (.+?) to (.+?)\."), lambda m: [f"attachment ({m[1]} versus {m[2]})"]),
    (re.compile(r"The product image changed in both (.+?) and (.+?)\."), lambda m: [m[1], m[2]]),
    (re.compile(r"The CTA changed from no label to “([^”]*)”\."), lambda m: [f"CTA label (none versus {m[1]})"]),
    (re.compile(r"The CTA changed from “([^”]*)” to “([^”]*)”\."), lambda m: [f"CTA label ({m[1]} versus {m[2]})"]),
    (re.compile(r"Primary ad copy language from (\w+) to (\w+)\."), lambda m: [f"ad copy language ({m[1]} versus "
                                                                              f"{m[2]})"]),
    (re.compile(r"The two captions are written in different languages\."), lambda m: ["caption language"]),
    (re.compile(r"Added an opening line to the existing ad copy\."), lambda m: ["opening line added to the ad copy"]),
    (_ADDS, lambda m: ["caption opening line"]),
    (re.compile(r"The traffic handoff also reports a CTA difference\."),
     lambda m: ["CTA label (reported by the traffic handoff)"]),
    (re.compile(r"The handoff confirms a different advertised PDF edition and destination\."),
     lambda m: ["advertised PDF edition", "destination"]),
    (re.compile(r"The planned comparison changed the presentation\."), lambda m: ["presentation (not verified)"]),
)
# Sentences that carry no change claim of their own.
_NEUTRAL = (
    _ROLE, _INCUMBENT, re.compile(r"Arm B contains the change\."),
    re.compile(r"Use the (?:served )?ad catalog and (?:the delivery playback window|export) to verify the treatment\."),
    re.compile(r"The caption opens with “[^”]*”\.?"), _BUTTON, _NO_CTA,
)
_HELD = (
    re.compile(r"Both arms shared (.+?)\.(?:\s|$)"),
    re.compile(r"^Same (.+?)\.(?:\s|$)"),
    re.compile(r"Design controls and observed settings: (.+?)\.(?:\s|$)"),
    re.compile(r"the matched conditions were (.+?)\.(?:\s|$)"),
    re.compile(r"the test kept (.+?) fixed\."),
)
_HELD_NORMAL = {"CTA label": "CTA", "total arm spend": "spend"}
# Compound held-fixed items split only where each part is a separate, unambiguous control (exact matches).
_HELD_SPLIT = {
    "platform and placement": ("platform", "placement"),
    "offer and CTA": ("offer", "CTA"),
    "media and original body copy": ("media", "original body copy"),
    "channel and delivery dates": ("channel", "delivery dates"),
    "mutually exclusive assignment roster and matched audit window": ("mutually exclusive assignment roster",
                                                                      "matched audit window"),
    "delivery dates and qualifying cohort": ("delivery dates", "qualifying cohort"),
}
# The record defers the treatment to the catalog and playback evidence.
_CATALOG_REF = re.compile(r"Use the (?:served )?ad catalog and (?:the delivery playback window|export) to verify the "
                          r"treatment\.")
_PRESENTATION = "presentation (not verified)"
_HANDOFF_CTA = "CTA label (reported by the traffic handoff)"


def _roles(cmp: ComparisonEvidence) -> Dict[str, Tuple[str, str]]:
    found: Dict[str, Tuple[str, str]] = {}
    for r in cmp.rows:
        t = r.changed_element
        m = _ROLE.search(t)
        if m:
            found.setdefault(r.arm_id, (m.group(1), m.group(0)))
        elif _INCUMBENT.search(t):
            found.setdefault(r.arm_id, ("control", _INCUMBENT.search(t).group(0)))
        elif _ADDS.search(t):
            found.setdefault(r.arm_id, ("treatment", _ADDS.search(t).group(0)))
    arm_ids = sorted(cmp.arms)
    roles = {a: found.get(a, (None, ""))[0] for a in arm_ids}
    if len(arm_ids) == 2 and sorted(roles.values(), key=str) == ["control", "treatment"]:
        return {a: found[a] for a in arm_ids}
    return {a: ("unlabelled", "") for a in arm_ids}


def _varied(cmp: ComparisonEvidence) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    items: List[str] = []
    leftovers: List[str] = []
    rows = sorted(cmp.rows, key=lambda r: (r.arm_id, r.delivery_id))
    captions = {r.arm_id: _CAPTION.search(r.changed_element) for r in rows}
    buttons = {}
    for r in rows:
        b = _BUTTON.search(r.changed_element)
        buttons[r.arm_id] = b.group(1) if b else ("" if _NO_CTA.search(r.changed_element) else None)
    for r in rows:
        rest = r.changed_element
        for rx, fn in _VARIED:
            for m in rx.finditer(rest):
                items += fn(m)
            rest = rx.sub(" ", rest)
        for rx in _NEUTRAL:
            rest = rx.sub(" ", rest)
        rest = " ".join(rest.split())
        if rest:
            leftovers.append(f"{r.arm_id}: {rest}")
    # Differences derived by comparing the two arms' quoted caption / button, only when no template sentence
    # already names that change (one change must not read as two).
    named = " ".join(items)
    if len(captions) > 1 and all(captions.values()) and len({m.group(1) for m in captions.values()}) > 1 \
            and not re.search(r"caption|opening line|ad copy language", named):
        items.append("caption opening")
    if len(buttons) > 1 and all(v is not None for v in buttons.values()) and len(set(buttons.values())) > 1 \
            and "CTA label" not in named:
        items.append("CTA label")
    return tuple(dict.fromkeys(items)), tuple(dict.fromkeys(leftovers))


def _held(cmp: ComparisonEvidence) -> Tuple[Tuple[str, ...], Optional[str]]:
    lists = []
    for r in sorted(cmp.rows, key=lambda r: (r.arm_id, r.delivery_id)):
        for rx in _HELD:
            m = rx.search(r.held_fixed)
            if m:
                parts = [p.strip() for p in re.split(r",\s*(?:and\s+)?", m.group(1)) if p.strip()]
                parts = [re.sub(r"^(?:and|same)\s+", "", p) for p in parts]
                out: List[str] = []
                for p in parts:
                    out.extend(_HELD_NORMAL.get(x, x) for x in _HELD_SPLIT.get(p, (p,)))
                lists.append(tuple(dict.fromkeys(out)))
                break
        else:
            lists.append(None)
    parsed = [x for x in lists if x is not None]
    if not parsed:
        return (), "held_fixed_not_parsed"
    first = parsed[0]
    if all(x == first for x in parsed) and len(parsed) == len(lists):
        return first, None
    common = tuple(p for p in first if all(p in x for x in parsed))
    return common, "held_fixed_differs_between_arm_records_intersection_used"


# ---------------------------------------------------------------- metric helpers

def _mv(name, unit, status, state, reason, exact, rounding, formula, inputs=(), sources=(), detail="",
        rep=None) -> MetricValue:
    if exact is None:
        rep, rounding = None, Rounding.NONE
    elif rep is None:
        rep = Decimal(int(exact)) if rounding is Rounding.INTEGER else reported(exact)
    return MetricValue(name, unit, Basis.HISTORICAL, status, state, reason, exact, rep, rounding, formula,
                       tuple(inputs), tuple(sources), (), (), detail)


def _withheld(name: str, unit: str, reason: str, detail: str = "") -> MetricValue:
    return _mv(name, unit, MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE, reason, None, Rounding.NONE,
               "not combined at arm level", detail=detail)


def _status(st: Status, value) -> Tuple[MetricStatus, ValueState]:
    if st is Status.PENDING:
        return MetricStatus.PENDING, ValueState.PENDING
    if st is Status.UNAVAILABLE or value is None:
        return MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE
    return MetricStatus.CONFIRMED, (ValueState.MEASURED_ZERO if value == 0 else ValueState.MEASURED)


def _meets(rate: MetricValue, limit: Decimal, op: str) -> Optional[bool]:
    """Exact settled rate against the limit (never the rounded value); None while unsettled."""
    if rate.status is not MetricStatus.CONFIRMED or rate.exact is None:
        return None
    return rate.exact <= Fraction(limit) if op == "<=" else rate.exact >= Fraction(limit)


def _delivery_direct(d: DeliveryEvidence, objective: str, metric: str) -> dict:
    """Per-delivery figures with the P2.1 formulas, for deliveries that are not a whole candidate."""
    did = d.delivery.delivery_id
    spend = money(d.delivery.spend_usd)
    o, s = d.outcome, d.secondary
    osrc = (o.source_id,) if o.source_id else ()
    ssrc = (s.source_id,) if s.source_id else ()
    sp = _mv("spend_usd", "USD", MetricStatus.CONFIRMED,
             ValueState.MEASURED_ZERO if spend == 0 else ValueState.MEASURED, "measured", Fraction(spend),
             Rounding.EXACT_MONEY, "delivery_report.spend_usd", sources=(did,), rep=spend)
    st, vs = _status(o.status, o.count)
    q = _mv("qualifying_outcomes", "count", st, vs, o.reason, Fraction(o.count) if st is MetricStatus.CONFIRMED
            else None, Rounding.INTEGER, "governing qualifying outcome count", sources=osrc,
            detail=f"settles {o.settles_on}" if st is MetricStatus.PENDING else "")
    if st is MetricStatus.CONFIRMED and o.count > 0:
        cpo = _mv("cost_per_outcome", "USD", st, ValueState.MEASURED, "measured", Fraction(spend) / o.count,
                  Rounding.REPORTED_HALF_EVEN, "spend_usd / qualifying_outcomes", sources=(did,) + osrc)
    elif st is MetricStatus.CONFIRMED:
        cpo = _mv("cost_per_outcome", "USD", MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE,
                  "zero_qualifying_outcomes", None, Rounding.NONE, "spend_usd / qualifying_outcomes")
    else:
        cpo = _mv("cost_per_outcome", "USD", st, vs, q.reason, None, Rounding.NONE, "spend_usd / qualifying_outcomes",
                  detail=q.detail)
    if objective == "cost_per_outcome":
        primary = cpo
    elif objective == "max_confirmed_outcomes":
        primary = _mv("max_confirmed_outcomes", "count", q.status, q.value_state, q.reason, q.exact, Rounding.INTEGER,
                      "qualifying_outcomes", sources=osrc, detail=q.detail)
    else:
        primary = _mv("net_value", "USD", MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE,
                      "no_candidate_value_terms", None, Rounding.NONE,
                      "value terms belong to a candidate; never borrowed (Q8)")
    sst, svs = _status(s.status, s.numerator)
    if sst is MetricStatus.CONFIRMED and s.denominator:
        rate = _mv(metric, "percent", sst, svs, svs.value, Fraction(100 * s.numerator, s.denominator),
                   Rounding.REPORTED_HALF_EVEN, "100 * numerator / denominator", sources=ssrc)
    else:
        sst = MetricStatus.UNAVAILABLE if sst is MetricStatus.CONFIRMED else sst
        rate = _mv(metric, "percent", sst, ValueState.PENDING if sst is MetricStatus.PENDING else
                   ValueState.UNAVAILABLE, s.reason, None, Rounding.NONE, "100 * numerator / denominator",
                   sources=ssrc, detail=f"Expected {s.settles_on}" if sst is MetricStatus.PENDING else "")
    return dict(spend=sp, q=q, cpo=cpo, primary=primary, rate=rate,
                n=s.numerator if s.status is Status.CONFIRMED else None, d=s.denominator)


# ---------------------------------------------------------------- arms

def _arm(arm_id: str, dids: Sequence[str], role: Tuple[str, str], a: ComparisonAssessment, ev: CaseEvidence,
         by_obs: Dict[frozenset, CandidateMetrics], devs: Dict[str, DeliveryEvidence],
         eligible_scopes: set) -> ArmResult:
    req = ev.request
    entry = by_obs.get(frozenset(dids))
    deliveries = []
    for did in dids:
        d = devs.get(did)
        if d is None:
            continue
        single = by_obs.get(frozenset([did]))
        if single is not None:
            f = dict(spend=single.spend, q=single.qualifying_outcomes, cpo=single.metric("cost_per_outcome"),
                     primary=single.primary, rate=single.secondary.rate, n=single.secondary.numerator,
                     d=single.secondary.denominator)
        else:
            f = _delivery_direct(d, req.objective, req.secondary_metric)
        deliveries.append(DeliveryResult(did, d.delivery.ad_id, d.delivery.scope_id, d.delivery.delivery_date,
                                         did in a.outside_eligible or d.delivery.scope_id not in eligible_scopes,
                                         f["spend"], f["q"], f["cpo"], f["primary"], f["rate"], f["n"], f["d"],
                                         _meets(f["rate"], money(req.secondary_limit_pct), req.secondary_operator)))
    if entry is None:
        combined, why = False, "not_a_candidate"
    elif len(dids) == 1:
        combined, why = True, "single_delivery"
    elif a.pooling == "verified":
        combined, why = True, "pooling_verified"
    else:
        combined, why = False, "pooling_unverified"
    cautions: List[str] = []
    if combined:
        spend, q, cpo, primary = entry.spend, entry.qualifying_outcomes, entry.metric("cost_per_outcome"), \
            entry.primary
        rate, n, den, meets = entry.secondary.rate, entry.secondary.numerator, entry.secondary.denominator, \
            entry.secondary.meets_limit
        if q.exact is not None and q.exact < SMALL_OUTCOMES:
            cautions.append(f"small_sample_outcomes:{int(q.exact)}<{SMALL_OUTCOMES}")
        if den is not None and den < SMALL_DENOMINATOR:
            cautions.append(f"small_sample_denominator:{den}<{SMALL_DENOMINATOR}")
    else:
        detail = "pooling not verified by the assignment record" if why == "pooling_unverified" else \
            "the arm's deliveries are not one candidate (outside or refill delivery); reported per delivery"
        spend = _withheld("spend_usd", "USD", why, detail)
        q = _withheld("qualifying_outcomes", "count", why, detail)
        cpo = _withheld("cost_per_outcome", "USD", why, detail)
        primary = _withheld(req.objective, "USD" if req.objective != "max_confirmed_outcomes" else "count", why, detail)
        rate = _withheld(req.secondary_metric, "percent", why, detail)
        n = den = meets = None
    ads = tuple(sorted({x.ad_id for x in deliveries}, key=_natural))
    scopes = tuple(sorted({x.scope_id for x in deliveries}, key=_natural))
    return ArmResult(arm_id, role[0], role[1], tuple(dids), ads, scopes, entry.candidate_id if entry else None,
                     combined, why, spend, q, cpo, primary, rate, n, den, meets, tuple(deliveries), tuple(cautions))


# ---------------------------------------------------------------- differences

def _worse(a: MetricValue, b: MetricValue) -> MetricValue:
    for m in (a, b):
        if m.status is MetricStatus.UNAVAILABLE:
            return m
    for m in (a, b):
        if m.status is MetricStatus.PENDING:
            return m
    return a


def _diff(name: str, unit: str, ref: ArmResult, oth: ArmResult, ref_m: MetricValue, oth_m: MetricValue,
          formula: str, transform=None, suppress: Optional[str] = None) -> MetricValue:
    src = tuple(dict.fromkeys(ref_m.source_ids + oth_m.source_ids))
    inputs = ((f"{ref.arm_id}", str(ref_m.reported)), (f"{oth.arm_id}", str(oth_m.reported)))
    if suppress:
        return _mv(name, unit, MetricStatus.NOT_APPLICABLE, ValueState.NOT_APPLICABLE, suppress, None, Rounding.NONE,
                   formula, inputs, src)
    if ref_m.status is not MetricStatus.CONFIRMED or oth_m.status is not MetricStatus.CONFIRMED \
            or ref_m.exact is None or oth_m.exact is None:
        w = _worse(ref_m, oth_m) if (ref_m.status is not MetricStatus.CONFIRMED
                                     or oth_m.status is not MetricStatus.CONFIRMED) else ref_m
        status = w.status if w.status in (MetricStatus.PENDING, MetricStatus.UNAVAILABLE) else MetricStatus.UNAVAILABLE
        state = ValueState.PENDING if status is MetricStatus.PENDING else ValueState.UNAVAILABLE
        return _mv(name, unit, status, state, w.reason if w.exact is None else "arm_value_unavailable", None,
                   Rounding.NONE, formula, inputs, src, w.detail)
    if transform is not None:
        exact, why = transform(ref_m.exact, oth_m.exact)
        if exact is None:
            return _mv(name, unit, MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE, why, None, Rounding.NONE,
                       formula, inputs, src)
    else:
        exact = oth_m.exact - ref_m.exact
    rounding = Rounding.INTEGER if unit == "count" else Rounding.REPORTED_HALF_EVEN
    return _mv(name, unit, MetricStatus.CONFIRMED, ValueState.MEASURED, "observed_difference", exact, rounding,
               formula, inputs + (("exact", f"{exact.numerator}/{exact.denominator}"),), src)


def _lift(r: Fraction, o: Fraction):
    if r == 0:
        return None, "zero_outcomes_in_reference_arm"
    return (o / r - 1) * 100, ""


def _advantage(ref: ArmResult, oth: ArmResult, suppress: Optional[str]) -> Tuple[MetricValue, Optional[str]]:
    """The leading arm's relative outcome advantage over the trailing arm (never the oriented lift)."""
    name, formula = "leading_arm_outcome_advantage_pct", \
        "100 * (leading_arm.qualifying_outcomes / trailing_arm.qualifying_outcomes - 1)"
    rq, oq = ref.qualifying_outcomes, oth.qualifying_outcomes
    src = tuple(dict.fromkeys(rq.source_ids + oq.source_ids))
    if suppress:
        return _mv(name, "percent", MetricStatus.NOT_APPLICABLE, ValueState.NOT_APPLICABLE, suppress, None,
                   Rounding.NONE, formula, sources=src), None
    if rq.status is not MetricStatus.CONFIRMED or oq.status is not MetricStatus.CONFIRMED:
        w = _worse(rq, oq)
        st = MetricStatus.PENDING if w.status is MetricStatus.PENDING else MetricStatus.UNAVAILABLE
        return _mv(name, "percent", st, ValueState.PENDING if st is MetricStatus.PENDING else ValueState.UNAVAILABLE,
                   w.reason, None, Rounding.NONE, formula, sources=src, detail=w.detail), None
    if rq.exact == oq.exact:
        return _mv(name, "percent", MetricStatus.CONFIRMED, ValueState.MEASURED_ZERO, "equal_outcomes", Fraction(0),
                   Rounding.REPORTED_HALF_EVEN, formula, (("leading_arm", "none"),), src), None
    lead, trail = (ref, oth) if rq.exact > oq.exact else (oth, ref)
    lq, tq = lead.qualifying_outcomes.exact, trail.qualifying_outcomes.exact
    inputs = (("leading_arm", lead.arm_id), ("trailing_arm", trail.arm_id), (lead.arm_id, str(lq)),
              (trail.arm_id, str(tq)))
    if tq == 0:
        return _mv(name, "percent", MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE, "zero_outcomes_in_trailing_arm",
                   None, Rounding.NONE, formula, inputs, src), lead.arm_id
    exact = (Fraction(lq) / tq - 1) * 100
    return _mv(name, "percent", MetricStatus.CONFIRMED, ValueState.MEASURED, "observed_difference", exact,
               Rounding.REPORTED_HALF_EVEN, formula, inputs + (("exact", f"{exact.numerator}/{exact.denominator}"),),
               src), lead.arm_id


def _seconds(ms: int) -> str:
    return f"{display(reported(Fraction(ms, 1000), 3))} s"


def _catalog_items(catalog: Sequence[CatalogFact], ref_id: str, oth_id: str, template: Sequence[str]) -> \
        Optional[List[str]]:
    """Differences the catalog and playback records show, reference arm first. None when an arm has no single ad."""
    per: Dict[str, List[CatalogFact]] = {}
    for f in catalog:
        per.setdefault(f.arm_id, []).append(f)
    if any(len({x.ad_id for x in per.get(a, [])}) != 1 for a in (ref_id, oth_id)):
        return None
    r, o = per[ref_id][0], per[oth_id][0]
    items: List[str] = []
    if (r.cta or "") != (o.cta or ""):
        items.append(f"CTA label ({r.cta or 'none'} versus {o.cta or 'none'})")
    rb, ob = r.media_path.rsplit("/", 1)[-1], o.media_path.rsplit("/", 1)[-1]
    if rb != ob:
        items.append(f"media file ({rb} versus {ob})")
    if (r.ad_copy or "") != (o.ad_copy or "") and not any(re.search(r"caption|opening line|ad copy", t)
                                                          for t in template):
        items.append("ad copy text")
    if r.played_window_ms and o.played_window_ms and r.played_window_ms != o.played_window_ms:
        (a1, b1), (a2, b2) = r.played_window_ms, o.played_window_ms
        items.append(f"played window ({_seconds(a1)} to {_seconds(b1)} versus {_seconds(a2)} to {_seconds(b2)})")
    return items


def _merge_varied(template: Sequence[str], cat: Optional[List[str]]) -> Tuple[Tuple[str, ...], Tuple[str, ...], str]:
    """Replace the generic template items with the catalog's specific differences. Returns (varied, catalog-derived
    items, note)."""
    if cat is None:
        return tuple(template), (), ""
    cta = [c for c in cat if c.startswith("CTA label (")]
    rest = [c for c in cat if not c.startswith("CTA label (")]
    out: List[str] = []
    used: List[str] = []
    note = ""
    for t in template:
        if t == _HANDOFF_CTA and cta:
            out += cta
            used += cta
            cta = []
        elif t == _PRESENTATION:
            add = cta + rest
            cta, rest = [], []
            if add:
                out += add
                used += add
            elif len(template) == 1:
                out.append(t)
                note = "the catalog and playback records show no difference between the arms"
            else:
                note = "the catalog and playback records show no difference beyond the recorded change"
        else:
            out.append(t)
    if _HANDOFF_CTA in out:
        note = (note + "; " if note else "") + "the catalog CTA labels match although the handoff reports a CTA " \
                                               "difference"
    return tuple(dict.fromkeys(out)), tuple(dict.fromkeys(used)), note


# ---------------------------------------------------------------- wording

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _num(x: Optional[Decimal]) -> str:
    return display(x) if x is not None else "n/a"


def _usd(x) -> str:
    """Money with two decimals (half-even on exact fractions; exact money is unchanged)."""
    return "n/a" if x is None else f"${reported(x):.2f}"


def _label(arm: ArmResult) -> str:
    return f"the {arm.role} ({arm.arm_id})" if arm.role in ("control", "treatment") else arm.arm_id


def _cap(s: str) -> str:
    """Capitalise a sentence start, but never a record identifier (arm_01, delivery_698)."""
    return s if re.match(r"(?:arm|delivery)_\d", s) else s[:1].upper() + s[1:]


def _join(items: Sequence[str]) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _metric_label(name: str) -> str:
    return name.replace("_", " ")


def _expected(m: MetricValue) -> Optional[str]:
    d = _DATE.search(m.detail or "")
    return d.group(0) if d else None


def _unsettled(m: MetricValue, deadline) -> str:
    """'pending until D[, after the decision deadline]' or 'unavailable'."""
    if m.status is MetricStatus.PENDING:
        d = _expected(m)
        if d is None:
            return "pending (no expected date recorded)"
        return f"pending until {d}" + (", after the decision deadline" if d > deadline.isoformat() else "")
    return "unavailable"


def _figures(who: str, spend: MetricValue, q: MetricValue, cpo: MetricValue, primary: MetricValue,
             rate: MetricValue, n, d, meets, ctx) -> str:
    objective, metric, limit, deadline = ctx
    if q.status is MetricStatus.CONFIRMED:
        s = f"{who} spent {_usd(spend.exact)} for {_num(q.reported)} qualifying outcomes"
        if cpo.status is MetricStatus.CONFIRMED:
            s += f" ({_usd(cpo.exact)} each)"
        elif q.exact == 0:
            s += " (no cost per outcome with zero qualifying outcomes)"
    else:
        s = f"{who} spent {_usd(spend.exact)} with qualifying outcomes {_unsettled(q, deadline)}"
    if objective == "net_value":
        s += f", net value {_usd(primary.exact)}" if primary.status is MetricStatus.CONFIRMED else \
            f", net value {_unsettled(primary, deadline)}"
    name = _metric_label(metric)
    if rate.status is MetricStatus.CONFIRMED:
        s += f", and its {name} was {_num(rate.reported)}% ({n}/{d})"
        if meets is not None:
            s += f", which {'met' if meets else 'missed'} the {_num(limit)}% limit"
    else:
        s += f", and its {name} is {_unsettled(rate, deadline)}"
    return s


def _arm_sentence(arm: ArmResult, ctx) -> str:
    if arm.combined:
        meets = arm.meets_limit if arm.secondary_rate.status is MetricStatus.CONFIRMED else None
        return _cap(_figures(_label(arm), arm.spend, arm.qualifying_outcomes, arm.cost_per_outcome, arm.primary,
                             arm.secondary_rate, arm.numerator, arm.denominator, meets, ctx)) + "."
    why = ("pooling of its deliveries is not verified by the assignment record" if arm.combine_reason ==
           "pooling_unverified" else "its deliveries are not one eligible candidate")
    per = "; ".join(
        _figures(d.delivery_id + (" (outside the assigned roster or eligible scope)" if d.outside_roster_or_scope
                                  else ""), d.spend, d.qualifying_outcomes, d.cost_per_outcome, d.primary,
                 d.secondary_rate, d.numerator, d.denominator, d.meets_limit, ctx) for d in arm.deliveries)
    return _cap(f"{_label(arm)} is reported per delivery because {why}, so no arm total is formed: {per}.")


def _advantage_sentence(ref: ArmResult, oth: ArmResult, adv: Optional[MetricValue], lift: Optional[MetricValue],
                        leading: Optional[str]) -> str:
    if adv is None or adv.status is not MetricStatus.CONFIRMED:
        return ""
    if leading is None:
        return f"Both arms had {_num(ref.qualifying_outcomes.reported)} qualifying outcomes, as tested."
    lead, trail = (ref, oth) if leading == ref.arm_id else (oth, ref)
    s = (f"{_cap(_label(lead))} had {_num(adv.reported)}% more qualifying outcomes than {_label(trail)}, as tested "
         f"({_num(lead.qualifying_outcomes.reported)} versus {_num(trail.qualifying_outcomes.reported)}).")
    if lead is ref and lift is not None and lift.status is MetricStatus.CONFIRMED:
        s += f" Measured as {_label(oth)} against {_label(ref)}, the observed lift is {_num(lift.reported)}%."
    return s


def _pending_items(arms: Sequence[ArmResult], deadline) -> List[Tuple[str, bool]]:
    """(clause, after-deadline) for each pending result, grouped by arm, metric and expected date."""
    groups: Dict[Tuple[str, str, str], List[str]] = {}
    for a in arms:
        units = [(a.qualifying_outcomes, a.secondary_rate, None)] if a.combined else \
            [(d.qualifying_outcomes, d.secondary_rate, d.delivery_id) for d in a.deliveries]
        for q, rate, did in units:
            for m, what in ((q, "qualifying outcomes"), (rate, rate.name.replace("_", " "))):
                if m.status is MetricStatus.PENDING:
                    groups.setdefault((_label(a), what, _expected(m) or ""), []).extend([did] if did else [])
    out = []
    for (who, what, date), dids in groups.items():
        whom = f"{who} ({', '.join(dids)})" if dids else who
        late = bool(date) and date > deadline.isoformat()
        out.append((f"{what} for {whom} pending" + (f" until {date}" if date else "") +
                    (", after the decision deadline" if late else ""), late))
    return out


def _finding(level: str, grade: str, arms: Sequence[ArmResult], ref: ArmResult, oth: ArmResult, varied,
             catalog_items: Sequence[str], ctx, reasons_text: str, spend_equal: bool, adv, lift, leading,
             late_pending: bool) -> str:
    vlist = _join(varied) if varied else "the recorded change"
    order = (ref, oth) if len(arms) == 2 else tuple(arms)
    body = " ".join(_arm_sentence(a, ctx) for a in order)
    advs = _advantage_sentence(ref, oth, adv, lift, leading) if grade != "contaminated" else ""
    if level == "no_comparison":
        parts = [f"Only {', '.join(a.arm_id for a in arms) or 'no arm'} is recorded, so no comparison can be made.",
                 body]
    elif grade == "contaminated":
        parts = ["Raw results, labelled contaminated.", body,
                 f"Assignment was not clean ({reasons_text}); the difference cannot be credited. A rerun with a "
                 f"fixed roster is needed."]
    elif grade == "incomplete":
        parts = ["Settled parts only; the comparison cannot be concluded at the cutoff.", body, advs,
                 "Results pending after the decision deadline cannot be used for today's booking." if late_pending
                 else ""]
    elif level == "single_element_credit":
        parts = [f"The randomized test isolates {vlist}.", body, advs]
    elif grade == "confounded":
        parts = ["Compared as tested.", body, advs,
                 f"{_cap(vlist)} changed together, so the difference cannot be credited to any single element."]
    elif grade == "treatment_unverified":
        parts = ["Observed only.", body, advs,
                 f"The catalog and playback records show {_join(catalog_items)}." if catalog_items else "",
                 "The treatment is not verified in the record, so no element is credited."]
    else:
        parts = ["Observed only.", body, advs,
                 "Assignment or pooling is not verified by a recorded audit, so no element is credited."
                 if grade == "assignment_unverified" else ""]
    if not spend_equal and grade != "contaminated":
        parts.append(f"Arm spend differs ({_usd(ref.spend.exact) if ref.combined else 'per delivery'} versus "
                     f"{_usd(oth.spend.exact) if oth.combined else 'per delivery'}), so the outcome-count lift is "
                     f"not reported and only cost per outcome is compared descriptively.")
    return " ".join(" ".join(p for p in parts if p).split())


# ---------------------------------------------------------------- one comparison

def analyze(ev: CaseEvidence, cc: CaseConstraints, cm: CaseMetrics, a: ComparisonAssessment) -> ComparisonAnalysis:
    req = ev.request
    cmp = next(c for c in ev.comparisons if c.comparison_id == a.comparison_id)
    devs = mev.delivery_index(ev)
    eligible = {s.scope.scope_id for s in ev.scopes if s.eligible}
    roles = _roles(cmp)
    entries_by_id = {e.candidate_id: e for e in cm.entries}
    by_obs = {frozenset(o.delivery_id for o in c.observations): entries_by_id[c.candidate_id]
              for c in cc.candidates.candidates}
    arms = tuple(_arm(aid, ids, roles[aid], a, ev, by_obs, devs, eligible) for aid, ids in a.arms)
    labelled = all(x.role in ("control", "treatment") for x in arms) and len(arms) == 2
    if labelled:
        ref = next(x for x in arms if x.role == "control")
        oth = next(x for x in arms if x.role == "treatment")
        orientation = "control_to_treatment"
    else:
        ref, oth = (arms[0], arms[1]) if len(arms) == 2 else (arms[0], arms[0])
        orientation = "arm_01_to_arm_02"

    # comparability checks
    checks: List[Check] = []
    two = len(arms) == 2
    checks.append(Check("two_arms", "pass" if two else "fail", f"{len(arms)} arm(s) recorded", (a.comparison_id,)))
    all_dids = [d for x in arms for d in x.delivery_ids]
    scopes = {devs[d].delivery.scope_id for d in all_dids if d in devs}
    checks.append(Check("same_scope", "pass" if len(scopes) == 1 else "fail", ",".join(sorted(scopes, key=_natural)),
                        tuple(sorted(scopes, key=_natural))))
    totals = {x.arm_id: sum((money(devs[d].delivery.spend_usd) for d in x.delivery_ids if d in devs), Decimal(0))
              for x in arms}
    spend_equal = two and len(set(totals.values())) == 1
    checks.append(Check("equal_spend", "pass" if spend_equal else ("fail" if two else "unknown"),
                        "; ".join(f"{k}={_usd(v)}" for k, v in sorted(totals.items())), tuple(all_dids)))
    dates = {x.arm_id: tuple(sorted({devs[d].delivery.delivery_date.isoformat() for d in x.delivery_ids if d in devs}))
             for x in arms}
    checks.append(Check("same_delivery_dates", "pass" if two and len(set(dates.values())) == 1 else
                        ("fail" if two else "unknown"), "; ".join(f"{k}={','.join(v)}" for k, v in sorted(dates.items())),
                        tuple(all_dids)))
    windows = {x.arm_id: tuple(sorted({devs[d].secondary.window_days for d in x.delivery_ids
                                       if d in devs and devs[d].secondary.window_days is not None})) for x in arms}
    checks.append(Check("same_secondary_window", "pass" if two and len(set(windows.values())) == 1 else
                        ("fail" if two else "unknown"),
                        "; ".join(f"{k}={','.join(map(str, v)) or 'none'}" for k, v in sorted(windows.items()))))
    checks.append(Check("arms_are_candidates", "pass" if all(x.candidate_id for x in arms) else "fail",
                        "; ".join(f"{x.arm_id}={x.candidate_id or 'none'}" for x in arms)))
    checks.append(Check("pooling", {"not_pooled": "pass", "verified": "pass"}.get(a.pooling, "fail"), a.pooling))
    checks.append(Check("deliveries_inside_eligible_scopes", "fail" if a.outside_eligible else "pass",
                        ",".join(a.outside_eligible), tuple(a.outside_eligible)))
    checks.append(Check("results_settled", "pass" if a.results == "settled" else "fail", a.results))

    # claim level: from the grade, only ever lowered
    level = CLAIM_BY_GRADE.get(a.causal_status, "descriptive_only")
    modifiers: List[str] = []

    def lower(to: str, why: str):
        nonlocal level
        if CLAIM_RANK.index(to) < CLAIM_RANK.index(level):
            level = to
        modifiers.append(why)

    if not two:
        lower("no_comparison", "missing_arm")
    if two and not spend_equal:
        lower("descriptive_only", "unequal_arm_spend")
    if not all(x.combined for x in arms):
        lower("descriptive_only", "arm_not_combinable")   # totals withheld; never below the grade's own level

    # observed differences (other minus reference)
    diffs: Tuple[MetricValue, ...] = ()
    if two and all(x.combined for x in arms):
        dl = [
            _diff("qualifying_outcomes_difference", "count", ref, oth, ref.qualifying_outcomes, oth.qualifying_outcomes,
                  "other_arm.qualifying_outcomes - reference_arm.qualifying_outcomes"),
            _diff("outcome_lift_pct", "percent", ref, oth, ref.qualifying_outcomes, oth.qualifying_outcomes,
                  "100 * (other_arm.qualifying_outcomes / reference_arm.qualifying_outcomes - 1)", _lift,
                  None if spend_equal else "unequal_spend_lift_suppressed"),
            _diff("cost_per_outcome_difference", "USD", ref, oth, ref.cost_per_outcome, oth.cost_per_outcome,
                  "other_arm.cost_per_outcome - reference_arm.cost_per_outcome"),
            _diff("secondary_difference_pp", "percent", ref, oth, ref.secondary_rate, oth.secondary_rate,
                  "other_arm.secondary_rate - reference_arm.secondary_rate (percentage points)"),
        ]
        if req.objective == "net_value":
            dl.append(_diff("net_value_difference", "USD", ref, oth, ref.primary, oth.primary,
                            "other_arm.net_value - reference_arm.net_value"))
        adv, leading = _advantage(ref, oth, None if spend_equal else "unequal_spend_advantage_suppressed")
        dl.append(adv)
        diffs = tuple(dl)
    else:
        adv, leading = None, None

    template_varied, leftovers = _varied(cmp)
    held, held_note = _held(cmp)

    catalog: List[CatalogFact] = []
    defers = any(_CATALOG_REF.search(r.changed_element) for r in cmp.rows)
    if a.causal_status == "treatment_unverified" or defers:
        for x in arms:
            for did in x.delivery_ids:
                d = devs.get(did)
                if d is None or d.ad is None:
                    continue
                segs = d.segments
                window = (min(s.segment_start_ms for s in segs), max(s.segment_end_ms for s in segs)) if segs else None
                catalog.append(CatalogFact(x.arm_id, d.ad.ad_id, d.ad.cta, d.ad.ad_copy, d.ad.media_path, window,
                                           tuple(s.segment_report_id for s in segs)))
    cat = _catalog_items(catalog, ref.arm_id, oth.arm_id, template_varied) if defers and two else None
    varied, catalog_items, catalog_note = _merge_varied(template_varied, cat)

    sizes = []
    cautions: List[str] = []
    for x in arms:
        sizes.append((f"{x.arm_id}.qualifying_outcomes",
                      str(int(x.qualifying_outcomes.exact)) if x.qualifying_outcomes.exact is not None else
                      x.qualifying_outcomes.status.value))
        sizes.append((f"{x.arm_id}.secondary_denominator", str(x.denominator) if x.denominator is not None else "n/a"))
        cautions += [f"{x.arm_id}:{c}" for c in x.cautions]

    limitations = ["no p-value or confidence interval: only aggregate counts per arm are recorded, not user-level data"]
    unavailable: List[str] = []
    if orientation == "arm_01_to_arm_02":
        limitations.append("arm roles are not labelled in the record; differences run from arm_01 to arm_02 and no "
                           "control is inferred")
    if held_note:
        limitations.append(held_note.replace("_", " "))
    if catalog_items:
        limitations.append("varied elements " + ", ".join(catalog_items) + " are read from the ad catalog and "
                           "playback records, as the test record directs; the treatment itself is not verified")
    if catalog_note:
        limitations.append(catalog_note)
    if leftovers:
        limitations.append("some change text matched no known template and is listed as unparsed")
    if cautions:
        limitations.append("small sample sizes are flagged as reporting cautions; they do not change the grade")
    contamination = sorted({m.group(0) for r in cmp.rows for m in CONTAMINATION.finditer(r.assignment_method)})
    reasons_text = "; ".join(x.lower() for x in contamination) or (
        "an arm includes a delivery outside the eligible scopes" if a.outside_eligible else "assignment not clean")
    if a.causal_status == "contaminated":
        unavailable.append(f"credited difference: assignment was not clean ({reasons_text})")
    elif a.causal_status == "confounded":
        unavailable.append(f"element credit: {_join(varied) if varied else 'several elements'} changed together")
    elif a.causal_status == "treatment_unverified":
        unavailable.append("element credit: the treatment is not verified in the record (P1.2 grade kept)")
    elif a.causal_status == "assignment_unverified":
        unavailable.append("element credit: assignment or pooling is not verified by a recorded audit")
    pend = _pending_items(arms, req.decision_deadline)
    if a.causal_status == "incomplete":
        unavailable.append("a concluded comparison: " + ("; ".join(p for p, _ in pend) or "a check is still open"))
    if "unequal_arm_spend" in modifiers:
        unavailable.append("outcome-count lift: arm spend differs")
    if "arm_not_combinable" in modifiers:
        unavailable.append("arm-level totals and differences: " + "; ".join(
            f"{x.arm_id} is reported per delivery ({x.combine_reason.replace('_', ' ')})"
            for x in arms if not x.combined))
    if "missing_arm" in modifiers:
        unavailable.append("any comparison: only one arm is recorded")

    ctx = (req.objective, req.secondary_metric, money(req.secondary_limit_pct), req.decision_deadline)
    lift = next((m for m in diffs if m.name == "outcome_lift_pct"), None)
    finding = _finding(level, a.causal_status, arms, ref, oth, varied, catalog_items, ctx, reasons_text,
                       spend_equal or not two, adv, lift, leading, any(late for _, late in pend))

    refs: List[EvidenceRef] = [EvidenceRef(req.case_id, mev.TABLE_REQUEST, mev.REQUEST, ("comparison",),
                                           detail=f"objective {req.objective}; cutoff {req.as_of}")]
    for r in sorted(cmp.rows, key=lambda r: (r.arm_id, r.delivery_id)):
        refs.append(EvidenceRef(cmp.comparison_id, TABLE_AB, "comparison", ("comparison",), r.delivery_id,
                                record_date=r.reported_on, detail=f"{r.arm_id}"))
    entries = {e.candidate_id: e for e in cm.entries}
    for x in arms:
        for did in x.delivery_ids:
            d = devs.get(did)
            if d is None:
                continue
            refs.append(EvidenceRef(did, mev.TABLE_DELIVERY, mev.USED, ("comparison",), did,
                                    record_date=d.delivery.delivery_date,
                                    detail=f"{x.arm_id} delivery spent {_usd(money(d.delivery.spend_usd))}"))
            if d.outcome.source_id:
                refs.append(EvidenceRef(d.outcome.source_id, mev.TABLE_OUTCOME,
                                        mev.PENDING if d.outcome.count is None else mev.USED, ("comparison",), did,
                                        record_date=d.outcome.reported_on, settles_on=d.outcome.settles_on))
            if d.secondary.source_id:
                refs.append(EvidenceRef(d.secondary.source_id, mev.TABLE_SECONDARY,
                                        mev.PENDING if d.secondary.numerator is None else mev.USED, ("comparison",),
                                        did, record_date=d.secondary.reported_on, settles_on=d.secondary.settles_on))
        if x.candidate_id and req.objective == "net_value":
            for r in entries[x.candidate_id].evidence:
                if "net_value" in r.supports and r.table == mev.TABLE_LIMIT:
                    refs.append(EvidenceRef(r.source_id, r.table, r.role, ("comparison",), record_date=r.record_date,
                                            effective_on=r.effective_on, detail=r.detail))
    for f in catalog:
        refs.append(EvidenceRef(f.ad_id, TABLE_ADS, "catalog", ("comparison",), detail=f"{f.arm_id} catalog record"))
        for sid in f.segment_ids:
            refs.append(EvidenceRef(sid, TABLE_SEGMENTS, "played_window", ("comparison",), detail=f"{f.arm_id} window"))

    return ComparisonAnalysis(
        case_id=req.case_id, comparison_id=a.comparison_id, status="analyzed", grade=a.causal_status,
        grade_reasons=a.reasons, claim_level=level, claim_modifiers=tuple(modifiers), orientation=orientation,
        reference_arm=ref.arm_id, other_arm=oth.arm_id, leading_arm=leading, arms=arms, checks=tuple(checks), differences=diffs,
        varied=varied, held_fixed=held, unparsed_change_text=leftovers, catalog=tuple(catalog),
        sample_sizes=tuple(sizes), cautions=tuple(cautions), limitations=tuple(limitations),
        unavailable_conclusions=tuple(unavailable), finding=finding, evidence=mev.canonical(refs))


def build_case_comparisons(ev: CaseEvidence, cc: CaseConstraints, cm: CaseMetrics) -> CaseComparisons:
    if not (ev.request.case_id == cc.case_id == cm.case_id):
        raise ValueError("evidence, constraints and metrics belong to different cases")
    analyses = tuple(analyze(ev, cc, cm, a) for a in sorted(cc.experiments, key=lambda a: _natural(a.comparison_id)))
    req = ev.request
    return CaseComparisons(req.case_id, req.objective, req.as_of, req.decision_deadline, analyses,
                           ev.hidden_comparisons)


def compute_case_comparisons(ds, case_id: str) -> CaseComparisons:
    from ..allocation.constraints import evaluate
    from ..evidence import build_case_evidence
    from .metrics import build_case_metrics
    ev = build_case_evidence(ds, case_id)
    cc = evaluate(ds, ev)
    return build_case_comparisons(ev, cc, build_case_metrics(ev, cc))


def comparisons_to_dict(cs: CaseComparisons) -> dict:
    return _jsonable(asdict(cs))


def comparisons_digest(cs: CaseComparisons) -> str:
    blob = json.dumps(comparisons_to_dict(cs), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def json_number(x):
    """A Decimal as a JSON-native number that serializes back to exactly the same decimal text.

    Integral values become ``int``; others become ``float`` only when ``repr(float)`` reproduces the decimal exactly
    (true for every 2-decimal reported value), so ``json.dumps`` writes the reported digits with no precision loss.
    Anything that would lose precision raises instead of being rounded silently.
    """
    if x is None or isinstance(x, (bool, int)):
        return x
    if isinstance(x, Decimal):
        if x == x.to_integral_value():
            return int(x)
        f = float(x)
        if Decimal(repr(f)) != x:
            raise ValueError(f"{x} cannot be written as a JSON number without loss")
        return f
    raise TypeError(f"not a contract number: {type(x).__name__}")


def _contract_metric(m: MetricValue) -> dict:
    return {"value": json_number(m.reported), "status": m.status.contract,
            "expected_on": _expected(m) if m.status is MetricStatus.PENDING else None}


def contract_entry(x: ComparisonAnalysis) -> dict:
    """The analyzed entry in ``comparisons_json`` key names, plus additive arm results (a view; P2.6 assembles).

    Every number is JSON-native (see ``json_number``), so ``json.dumps`` needs no custom encoder. Arms that are not
    combined carry ``null`` totals and their per-delivery results under ``deliveries``.
    """
    def secondary(rate, n, d, meets):
        return dict(_contract_metric(rate), numerator=n, denominator=d, meets_limit=meets)

    arms = []
    for a in x.arms:
        arms.append({
            "arm_id": a.arm_id, "role": a.role, "delivery_ids": list(a.delivery_ids), "combined": a.combined,
            "combine_reason": a.combine_reason,
            "spend_usd": json_number(a.spend.reported), "qualifying_outcomes": _contract_metric(a.qualifying_outcomes),
            "cost_per_outcome_usd": _contract_metric(a.cost_per_outcome),
            "primary": dict(_contract_metric(a.primary), name=a.primary.name),
            # settled limit status only: a P2.1 worst-case-bound verdict on a pending rate stays on ArmResult
            "secondary": secondary(a.secondary_rate, a.numerator, a.denominator,
                                   a.meets_limit if a.combined and a.secondary_rate.status is MetricStatus.CONFIRMED
                                   else None),
            "deliveries": [{"delivery_id": d.delivery_id, "outside_roster_or_scope": d.outside_roster_or_scope,
                            "spend_usd": json_number(d.spend.reported),
                            "qualifying_outcomes": _contract_metric(d.qualifying_outcomes),
                            "cost_per_outcome_usd": _contract_metric(d.cost_per_outcome),
                            "secondary": secondary(d.secondary_rate, d.numerator, d.denominator, d.meets_limit)}
                           for d in a.deliveries] if not a.combined else [],
        })
    return {
        "status": x.status, "comparison_id": x.comparison_id, "arms": [a.arm_id for a in x.arms],
        "varied": list(x.varied), "held_fixed": list(x.held_fixed), "finding": x.finding,
        "causal_status": {"grade": x.grade, "reasons": list(x.grade_reasons)},
        "arm_results": arms,
    }
