"""P1.2 constraint intelligence: one place where every funding constraint is evaluated.

Inputs are P0 evidence, P1.1 candidates, the explicit text rules (``rules.py``)
and the A/B assessment (``experiments.py``). Output is a ``CaseConstraints``:

* one ``ConstraintResult`` per (candidate, constraint), each with an outcome
  (PASS / FAIL / HOLD / NOT_APPLICABLE / INFO), a certainty, a machine reason
  code, the supporting record IDs and what could change it;
* a ``Verdict`` per candidate: REJECTED (a confirmed constraint fails),
  HELD (a constraint cannot be evaluated reliably; engineering decision Q3)
  or ELIGIBLE;
* the caps (budget, scope, ad limit, shared) and discrete booking structures
  that the optimizer (P1.3) must respect, and per-candidate value terms;
* case-level results: follow-up conditions, test parameters, reference
  extracts, experiment grades and unresolved text.

No allocation happens here. No rule is applied unless a dataset field or an
explicit sentence template states it.
"""
from __future__ import annotations

import enum
import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Tuple

from ..dataset import Dataset, _natural
from ..evidence import CaseEvidence, build_case_evidence
from ..records import AdLimit
from ..temporal import Status
from .candidates import Candidate, CandidateSet, ValueState, _jsonable, build_candidates
from .experiments import ComparisonAssessment, assess_comparisons
from .numeric import money
from .rules import Ambiguity, QuestionParse, classify_limit_reason, parse_question, word_int


class Outcome(str, enum.Enum):
    PASS = "pass"
    FAIL = "fail"
    HOLD = "hold"
    NOT_APPLICABLE = "not_applicable"
    INFO = "info"


class Certainty(str, enum.Enum):
    CONFIRMED = "confirmed"   # from a dataset field or an exact sentence template
    AMBIGUOUS = "ambiguous"   # wording or data could not be interpreted reliably


class Verdict(str, enum.Enum):
    ELIGIBLE = "eligible"
    REJECTED = "rejected"
    HELD = "held"


@dataclass(frozen=True)
class ConstraintResult:
    constraint: str
    subject: str                     # candidate id, or "case"
    outcome: Outcome
    certainty: Certainty
    reason: str
    detail: str = ""
    source_ids: Tuple[str, ...] = ()
    values: Tuple[Tuple[str, str], ...] = ()
    can_change: Optional[str] = None


@dataclass(frozen=True)
class Cap:
    cap_id: str
    kind: str                        # budget | scope | ad_limit | shared
    members: Tuple[str, ...]         # candidate ids
    amount_usd: Decimal
    source_ids: Tuple[str, ...]


@dataclass(frozen=True)
class BookingOption:
    candidate_id: str
    price_usd: Decimal
    source_ids: Tuple[str, ...]


@dataclass(frozen=True)
class BookingStructure:
    kind: str                        # indivisible_blocks | full_budget_alternatives
    at_most: int
    options: Tuple[BookingOption, ...]
    require_positive_net: bool
    projection: str                  # how the text says to project outcomes
    source: str                      # question+limits | limits


@dataclass(frozen=True)
class ValueTerm:
    candidate_id: str
    value_per_outcome_usd: Decimal   # contribution or outcome value, before incentive
    incentive_per_outcome_usd: Decimal
    net_per_outcome_usd: Decimal
    source: str                      # request_outcome_value | question_terms | limit_terms
    source_ids: Tuple[str, ...]


@dataclass(frozen=True)
class CandidateDecision:
    candidate_id: str
    verdict: Verdict
    primary_reason: Optional[str]
    reasons: Tuple[str, ...]         # every FAIL/HOLD reason, in evaluation order
    results: Tuple[ConstraintResult, ...]


@dataclass(frozen=True)
class CaseConstraints:
    case_id: str
    candidates: CandidateSet
    decisions: Tuple[CandidateDecision, ...]
    caps: Tuple[Cap, ...]
    structures: Tuple[BookingStructure, ...]
    value_terms: Tuple[ValueTerm, ...]
    case_results: Tuple[ConstraintResult, ...]
    experiments: Tuple[ComparisonAssessment, ...]
    ambiguities: Tuple[Ambiguity, ...]
    question: QuestionParse

    def decision(self, candidate_id: str) -> CandidateDecision:
        return {d.candidate_id: d for d in self.decisions}[candidate_id]

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("candidates")          # covered by the P1.1 digest
        return _jsonable(d)

    def digest(self) -> str:
        blob = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- helpers

def _vals(**kw) -> Tuple[Tuple[str, str], ...]:
    out = []
    for k in sorted(kw):
        v = kw[k]
        if v is None:
            continue
        if isinstance(v, Fraction):
            v = str(v.numerator) if v.denominator == 1 else f"{v.numerator}/{v.denominator}"
        out.append((k, str(v)))
    return tuple(out)


def _limit_fraction(x: float) -> Fraction:
    return Fraction(money(x))


def _passes(rate: Fraction, op: str, limit: Fraction) -> bool:
    return rate <= limit if op == "<=" else rate >= limit


_STEM = re.compile(r"[a-z]+")


def _stems(text: str) -> List[str]:
    return [w.rstrip("s")[:6] for w in _STEM.findall(text.lower()) if len(w) >= 3]


class _Ctx:
    def __init__(self, ds: Dataset, ev: CaseEvidence, cset: CandidateSet, qp: QuestionParse):
        self.ds, self.ev, self.cset, self.qp = ds, ev, cset, qp
        self.req = ev.request
        self.limit = _limit_fraction(self.req.secondary_limit_pct)
        self.limits_by_id: Dict[str, AdLimit] = {
            l.limit_id: l for ls in ds.limits_by_scope.values() for l in ls}
        self.devs = {d.delivery.delivery_id: d for d in ev._all_delivery_evidence()}
        self.results: Dict[str, List[ConstraintResult]] = {c.candidate_id: [] for c in cset.candidates}
        self.case_results: List[ConstraintResult] = []
        self.caps: List[Cap] = []
        self.structures: List[BookingStructure] = []
        self.value_terms: List[ValueTerm] = []

    def add(self, c: Candidate, constraint, outcome, reason, certainty=Certainty.CONFIRMED, detail="",
            source_ids=(), values=(), can_change=None):
        self.results[c.candidate_id].append(ConstraintResult(
            constraint, c.candidate_id, outcome, certainty, reason, detail, tuple(source_ids), values, can_change))

    def add_case(self, constraint, outcome, reason, certainty=Certainty.CONFIRMED, detail="", source_ids=(),
                 values=(), can_change=None):
        self.case_results.append(ConstraintResult(
            constraint, "case", outcome, certainty, reason, detail, tuple(source_ids), values, can_change))

    def hold_all(self, constraint, reason, detail, certainty=Certainty.AMBIGUOUS):
        for c in self.cset.candidates:
            self.add(c, constraint, Outcome.HOLD, reason, certainty, detail)


# ---------------------------------------------------------------- data-level constraints

def _eligibility(x: _Ctx, c: Candidate):
    x.add(c, "scope_eligibility", Outcome.PASS, "scope_eligible", source_ids=(c.scope_id,))
    x.add(c, "campaign_ad", Outcome.PASS, "campaign_ad", source_ids=(c.ad_id,))


def _scope_cap(x: _Ctx, c: Candidate):
    if c.scope_cap_usd is None:
        x.add(c, "scope_cap", Outcome.NOT_APPLICABLE, "uncapped_scope",
              detail="no scope-level cap recorded (approved decision Q5)", source_ids=(c.scope_id,))
    elif c.scope_cap_usd == 0:
        x.add(c, "scope_cap", Outcome.FAIL, "scope_cap_zero", detail="explicit zero cap (Q5)",
              source_ids=(c.scope_id,), values=_vals(cap_usd=c.scope_cap_usd))
    else:
        x.add(c, "scope_cap", Outcome.PASS, "scope_cap", source_ids=(c.scope_id,),
              values=_vals(cap_usd=c.scope_cap_usd))


def _ad_limit(x: _Ctx, c: Candidate, block_opts: List[BookingOption], alt_opts: List[BookingOption]):
    lim = c.ad_limit
    if lim is None:
        x.add(c, "ad_limit", Outcome.NOT_APPLICABLE, "no_ad_limit")
        return
    if lim.active_limit_id is None:
        x.add(c, "ad_limit", Outcome.NOT_APPLICABLE, "no_limit_in_force",
              detail="limit rows exist but none is effective at as_of",
              source_ids=lim.scheduled_limit_ids, can_change="scheduled limit takes effect")
        return
    row = x.limits_by_id[lim.active_limit_id]
    fam, nums = classify_limit_reason(row.reason)
    src = (lim.active_limit_id,)
    vals = _vals(max_spend_usd=lim.max_spend_usd, remaining_capacity=lim.remaining_capacity, family=fam,
                 effective_on=lim.effective_on)
    later = f"scheduled: {', '.join(lim.scheduled_limit_ids)}" if lim.scheduled_limit_ids else None
    if lim.blocked:
        x.add(c, "ad_limit", Outcome.FAIL, "ad_limit_blocked", detail=row.reason, source_ids=src, values=vals,
              can_change=later)
        return
    if fam in ("provisional", "next_window", "not_approved_current"):
        x.add(c, "ad_limit", Outcome.HOLD, "limit_text_conflicts_with_dates", Certainty.AMBIGUOUS,
              detail=f"active by date but worded as {fam}: {row.reason}", source_ids=src, values=vals)
        return
    if fam == "test_slot_terms":
        x.add(c, "ad_limit", Outcome.PASS, "ad_limit", source_ids=src, values=vals)
        x.add(c, "test_slot_terms", Outcome.INFO, "test_slot_terms_recorded",
              detail=f"experiment-slot logistics, not a creative condition: {row.reason}", source_ids=src)
        return
    if fam == "creative_requirement":
        x.add(c, "ad_limit", Outcome.PASS, "ad_limit", source_ids=src, values=vals)
        x.add(c, "creative_prerequisite", Outcome.HOLD, "creative_inspection_required",
              detail=f"signed placement condition must be checked against the creative: {row.reason}",
              source_ids=src, can_change="creative inspection confirms compliance (P6)")
        return
    if fam in ("indivisible_block", "finance_terms"):
        price = money(nums[0]) if nums else None
        if price is None or lim.max_spend_usd is None or price != lim.max_spend_usd:
            x.add(c, "ad_limit", Outcome.HOLD, "booking_price_mismatch", Certainty.AMBIGUOUS,
                  detail=f"quoted ${nums[0] if nums else '?'} vs max_spend {lim.max_spend_usd}",
                  source_ids=src, values=vals)
            return
        x.add(c, "ad_limit", Outcome.PASS, "signed_booking_price", source_ids=src, values=vals)
        (block_opts if fam == "indivisible_block" else alt_opts).append(BookingOption(c.candidate_id, price, src))
        return
    x.add(c, "ad_limit", Outcome.PASS, "ad_limit", source_ids=src, values=vals)


def _primary(x: _Ctx, c: Candidate):
    o = c.outcome
    src = tuple(ob.outcome_source_id for ob in c.observations if ob.outcome_source_id)
    if o.state is ValueState.MEASURED:
        x.add(c, "primary_evidence", Outcome.PASS, "outcome_measured", source_ids=src,
              values=_vals(outcomes=o.count, spend_usd=c.spend_usd))
    elif o.state is ValueState.MEASURED_ZERO:
        x.add(c, "primary_evidence", Outcome.FAIL, "outcome_measured_zero",
              detail="settled count is 0: cost per outcome has a zero denominator (unavailable) and the ad "
                     "showed no qualifying outcome per dollar; the secondary metric is assessed independently",
              source_ids=src, values=_vals(outcomes=0, spend_usd=c.spend_usd),
              can_change="new delivery with qualifying outcomes")
    elif o.state is ValueState.PENDING:
        when = "after the decision deadline" if o.settles_after_deadline else "by the decision deadline"
        x.add(c, "primary_evidence", Outcome.FAIL, "outcome_pending",
              detail=f"qualifying count still expected; settles {o.settles_on} ({when})",
              source_ids=src, values=_vals(settles_on=o.settles_on, after_deadline=o.settles_after_deadline),
              can_change=f"settled report on {o.settles_on}")
    elif o.reason == "non_comparable_observations":
        x.add(c, "primary_evidence", Outcome.HOLD, "non_comparable_observations", Certainty.AMBIGUOUS,
              detail="deliveries belong to different experiment arms and are not pooled (Q1)")
    else:
        x.add(c, "primary_evidence", Outcome.FAIL, "outcome_unavailable", detail="no qualifying report at cutoff",
              can_change="a qualifying outcome report")


def _secondary(x: _Ctx, c: Candidate, worst_case: Optional[dict]):
    s, req = c.secondary, x.req
    src = tuple(ob.secondary_source_id for ob in c.observations if ob.secondary_source_id)
    base = dict(metric=req.secondary_metric, operator=req.secondary_operator, limit_pct=req.secondary_limit_pct)
    if s.state.settled:
        ok = _passes(s.rate_pct, req.secondary_operator, x.limit)
        reason = "secondary_meets_limit" if ok else (
            "secondary_exceeds_limit" if req.secondary_operator == "<=" else "secondary_below_floor")
        x.add(c, "secondary_threshold", Outcome.PASS if ok else Outcome.FAIL, reason, source_ids=src,
              values=_vals(numerator=s.numerator, denominator=s.denominator, rate_pct=s.rate_pct, **base))
        return
    if s.state is ValueState.PENDING:
        if worst_case and worst_case.get("target") == c.candidate_id:
            wc = worst_case
            ok = wc["worst"] <= wc["limit"]
            x.add(c, "secondary_threshold", Outcome.PASS if ok else Outcome.FAIL,
                  "secondary_worst_case_within_limit" if ok else "secondary_worst_case_exceeds_limit",
                  detail="pending audit bounded by the question's reconciled worst case",
                  source_ids=src, values=_vals(best_pct=wc["best"], worst_pct=wc["worst"],
                                               tolerable_additional=wc["tolerance"], **base))
            return
        when = "after the decision deadline" if s.settles_after_deadline else "by the decision deadline"
        x.add(c, "secondary_threshold", Outcome.FAIL, "secondary_pending",
              detail=f"secondary result still expected; settles {s.settles_on} ({when})", source_ids=src,
              values=_vals(denominator=s.denominator, settles_on=s.settles_on, **base),
              can_change=f"settled report on {s.settles_on} within the limit")
        return
    if s.reason == "non_comparable_observations":
        x.add(c, "secondary_threshold", Outcome.HOLD, "non_comparable_observations", Certainty.AMBIGUOUS)
    else:
        x.add(c, "secondary_threshold", Outcome.FAIL, "secondary_unavailable",
              detail=f"no usable {req.secondary_metric} value at cutoff ({s.reason})",
              can_change="a secondary report")


# ---------------------------------------------------------------- text-level constraints

def _worst_case(x: _Ctx) -> Optional[dict]:
    qp = x.qp
    parts = {k: qp.of(k) for k in ("worst_case_cohort", "worst_case_bound", "worst_case_observed",
                                   "worst_case_requirement")}
    if not any(parts.values()):
        return None
    if not all(len(v) == 1 for v in parts.values()):
        x.add_case("worst_case_bound", Outcome.HOLD, "worst_case_incomplete", Certainty.AMBIGUOUS,
                   detail="worst-case sentences present but not all four parts parsed")
        return {"target": None}
    co, bd, ob, rq = (parts[k][0] for k in ("worst_case_cohort", "worst_case_bound", "worst_case_observed",
                                            "worst_case_requirement"))
    n, adj, unres = int(co.get("cohort")), int(co.get("adjudicated")), word_int(co.get("unresolved"))
    den, k, adj2 = int(bd.get("denominator")), int(ob.get("observed")), int(ob.get("adjudicated"))
    limit = Fraction(money(rq.get("limit")))
    consistent = n == den and adj + unres == n and adj == adj2 and limit == x.limit
    pending = [c for c in x.cset.candidates
               if c.secondary.state is ValueState.PENDING and c.secondary.denominator == n]
    if not consistent or len(pending) != 1:
        x.add_case("worst_case_bound", Outcome.HOLD, "worst_case_inconsistent", Certainty.AMBIGUOUS,
                   detail=f"cohort {n}, adjudicated {adj}+{unres}, denominator {den}, limit {limit}, "
                          f"pending candidates with denominator {n}: {len(pending)}")
        return {"target": None}
    best, worst = Fraction(100 * k, n), Fraction(100 * (k + unres), n)
    tolerance = math.floor(limit * n / 100) - k
    wc = dict(target=pending[0].candidate_id, best=best, worst=worst, limit=limit, tolerance=tolerance)
    x.add_case("worst_case_bound", Outcome.INFO, "worst_case_parsed", detail=rq.get("variant") or "",
               values=_vals(target=wc["target"], best_pct=best, worst_pct=worst, tolerance=tolerance,
                            cohort=n, observed=k, unresolved=unres))
    return wc


def _second_metric(x: _Ctx, c: Candidate):
    for rule in x.qp.of("zero_second_metric"):
        wanted = _stems(rule.get("what") or "")
        metrics = sorted({m for ob in c.observations for m in x.devs[ob.delivery_id].other_secondary})
        hits = [m for m in metrics if all(any(t.startswith(w) or w.startswith(t) for t in _stems(m.replace("_", " ")))
                                          for w in wanted)]
        if len(hits) != 1:
            x.add(c, "second_metric_gate", Outcome.HOLD, "second_metric_not_identified", Certainty.AMBIGUOUS,
                  detail=f"'{rule.get('what')}' matched {hits or 'no'} metric(s) among {metrics}")
            continue
        m = hits[0]
        res = [x.devs[ob.delivery_id].other_secondary[m] for ob in c.observations]
        src = tuple(r.source_id for r in res if r.source_id)
        if any(r.status is Status.PENDING for r in res):
            x.add(c, "second_metric_gate", Outcome.FAIL, "second_metric_pending", source_ids=src,
                  values=_vals(metric=m))
        elif any(r.status is not Status.CONFIRMED for r in res):
            x.add(c, "second_metric_gate", Outcome.FAIL, "second_metric_unavailable", source_ids=src,
                  values=_vals(metric=m))
        else:
            num, den = sum(r.numerator for r in res), sum(r.denominator for r in res)
            ok = num == 0
            x.add(c, "second_metric_gate", Outcome.PASS if ok else Outcome.FAIL,
                  "second_metric_zero" if ok else "second_metric_nonzero", source_ids=src,
                  values=_vals(metric=m, numerator=num, denominator=den, required="0"))


def _min_outcomes(x: _Ctx, c: Candidate):
    for rule in x.qp.of("min_confirmed_outcomes"):
        n = int(rule.get("n"))
        ok = c.outcome.state.settled and c.outcome.count >= n
        x.add(c, "min_confirmed_outcomes", Outcome.PASS if ok else Outcome.FAIL,
              "min_outcomes_met" if ok else "below_min_confirmed_outcomes",
              values=_vals(required=n, confirmed=c.outcome.count if c.outcome.state.settled else None),
              can_change=None if ok else f"at least {n} confirmed outcomes")


def _value_terms(x: _Ctx, c: Candidate):
    req = x.req
    if req.objective != "net_value":
        return
    inc = money(req.incentive_cost_usd) or Decimal(0)
    if req.outcome_value_usd is not None:
        v = money(req.outcome_value_usd)
        x.value_terms.append(ValueTerm(c.candidate_id, v, inc, v - inc, "request_outcome_value", (req.case_id,)))
        x.add(c, "value_terms", Outcome.PASS, "request_outcome_value", values=_vals(value_per_outcome=v))
        return
    for rule in x.qp.of("contribution_terms"):
        terms = {rule.get("ad_a"): rule.get("amount_a"), rule.get("ad_b"): rule.get("amount_b")}
        eff = rule.get("date")
        if c.ad_id in terms:
            if eff > req.as_of.isoformat():
                x.add(c, "value_terms", Outcome.HOLD, "value_terms_not_effective", Certainty.CONFIRMED,
                      values=_vals(effective_on=eff))
                return
            v = money(terms[c.ad_id])
            x.value_terms.append(ValueTerm(c.candidate_id, v, inc, v - inc, "question_terms", (req.case_id,)))
            x.add(c, "value_terms", Outcome.PASS, "question_contribution_terms",
                  values=_vals(contribution=v, incentive=inc, effective_on=eff))
            return
    lim = c.ad_limit
    if lim and lim.active_limit_id:
        fam, nums = classify_limit_reason(x.limits_by_id[lim.active_limit_id].reason)
        if fam == "finance_terms" and len(nums) >= 2:
            v = money(nums[1])
            x.value_terms.append(ValueTerm(c.candidate_id, v, inc, v - inc, "limit_terms", (lim.active_limit_id,)))
            x.add(c, "value_terms", Outcome.PASS, "signed_limit_contribution_terms",
                  source_ids=(lim.active_limit_id,), values=_vals(contribution=v, incentive=inc))
            return
    x.add(c, "value_terms", Outcome.HOLD, "value_terms_missing", Certainty.CONFIRMED,
          detail="net_value objective without outcome value or effective contribution terms",
          can_change="signed contribution terms effective by as_of")


def _shared_caps(x: _Ctx):
    members_rules = x.qp.of("shared_cap_members")
    values = x.qp.of("shared_cap_value")
    for i, mr in enumerate(members_rules):
        ads = {mr.get("ad_a"), mr.get("ad_b")}
        members = tuple(c.candidate_id for c in x.cset.candidates if c.ad_id in ads)
        dated = sorted((v.get("date"), money(v.get("amount"))) for v in values)
        in_force = [d for d in dated if d[0] <= x.req.as_of.isoformat()]
        if not in_force:
            for c in x.cset.candidates:
                if c.candidate_id in members:
                    x.add(c, "shared_cap", Outcome.HOLD, "shared_cap_value_not_in_force", Certainty.AMBIGUOUS)
            continue
        date, amount = in_force[-1]
        cap_id = f"shared_cap_{i + 1}"
        x.caps.append(Cap(cap_id, "shared", members, amount, (x.req.case_id,)))
        x.add_case("shared_cap", Outcome.INFO, "shared_cap_in_force",
                   values=_vals(ads=",".join(sorted(ads)), amount_usd=amount, effective_on=date,
                                superseded=";".join(f"{d}:{a}" for d, a in in_force[:-1]) or None,
                                scheduled=";".join(f"{d}:{a}" for d, a in dated if d > x.req.as_of.isoformat())
                                or None))
        for c in x.cset.candidates:
            if c.candidate_id in members:
                x.add(c, "shared_cap", Outcome.PASS, "shared_cap_member", values=_vals(cap_id=cap_id,
                                                                                       amount_usd=amount))


def _structures(x: _Ctx, block_opts, alt_opts):
    qp = x.qp
    q_block = qp.has("block_at_most_one") or qp.has("block_no_partial")
    q_alt = qp.has("alternatives_full_budget")
    if block_opts:
        x.structures.append(BookingStructure(
            "indivisible_blocks", 1, tuple(block_opts), False,
            "floor(price * historical outcomes / historical spend)" if qp.has("block_projection") else "unstated",
            "question+limits" if q_block else "limits"))
    elif q_block:
        x.hold_all("booking_structure", "block_rule_without_signed_blocks",
                   "question requires one complete block but no active signed block limit exists")
    if alt_opts:
        x.structures.append(BookingStructure(
            "full_budget_alternatives", 1, tuple(alt_opts), qp.has("alternatives_positive_net"),
            "floor(price * historical outcomes / historical spend)" if qp.has("alternatives_projection")
            else "unstated", "question+limits" if q_alt else "limits"))
    elif q_alt:
        x.hold_all("booking_structure", "alternatives_rule_without_signed_terms",
                   "question names full-budget alternatives but no active signed finance terms exist")
    if qp.has("single_booking_choice") and not (block_opts or alt_opts):
        x.add_case("booking_structure", Outcome.HOLD, "single_choice_without_signed_options", Certainty.AMBIGUOUS,
                   detail="question describes choosing one booking but no signed block or terms are active")
    for r in qp.of("one_more_block"):
        amount = money(r.get("amount"))
        same = amount == money(x.req.budget_usd)
        x.add_case("booking_structure", Outcome.INFO, "one_more_block_stated", Certainty.AMBIGUOUS,
                   detail="'one more block' equals the budget; whether it must go to a single product is not "
                          "stated as a rule" if same else "block amount differs from the request budget",
                   values=_vals(amount_usd=amount, budget_usd=x.req.budget_usd))
    if qp.has("fixed_option_plan"):
        x.hold_all("booking_structure", "fixed_option_plan_not_parsed",
                   "fixed booking options with pooled projected secondary are described only in text (P3)")


def _creative_text(x: _Ctx):
    for r in x.qp.of("creative_prerequisite") + x.qp.of("creative_must_run_in_full"):
        x.hold_all("creative_prerequisite", "creative_inspection_required",
                   f"placement approval depends on the creative: {r.sentence}", Certainty.CONFIRMED)


def _cross_checks(x: _Ctx):
    req = x.req
    for r in x.qp.of("audited_rate_floor"):
        ok = req.secondary_operator == ">=" and Fraction(money(r.get("limit"))) == x.limit
        if ok:
            x.add_case("secondary_threshold", Outcome.PASS, "text_floor_matches_request",
                       values=_vals(limit_pct=r.get("limit")))
        else:
            x.hold_all("secondary_threshold", "text_floor_conflicts_with_request",
                       f"text floor {r.get('limit')}% vs request {req.secondary_operator} {req.secondary_limit_pct}")
    for r in x.qp.of("secondary_cap_restated") + x.qp.of("secondary_cap_every_market"):
        if Fraction(money(r.get("limit"))) == x.limit:
            x.add_case("secondary_threshold", Outcome.PASS, "text_limit_matches_request",
                       values=_vals(limit_pct=r.get("limit")))
        else:
            x.hold_all("secondary_threshold", "text_limit_conflicts_with_request",
                       f"text limit {r.get('limit')}% vs request {req.secondary_limit_pct}")
    budget = money(req.budget_usd)
    for r in x.qp.of("budget_restated"):
        amt = money(r.get("amount"))
        x.add_case("budget", Outcome.PASS if amt == budget else Outcome.INFO,
                   "text_budget_matches_request" if amt == budget else "text_amount_differs_from_budget",
                   Certainty.CONFIRMED if amt == budget else Certainty.AMBIGUOUS,
                   detail=r.sentence[:160], values=_vals(text_amount=amt, budget_usd=budget))
    if x.qp.has("dual_safety_gate") and not x.qp.has("zero_second_metric"):
        x.hold_all("second_metric_gate", "dual_gate_without_parsed_second_metric",
                   "question requires two safety checks but the second metric sentence was not parsed")


def _parameters(x: _Ctx):
    for r in x.qp.of("followup_only_if_settled_zero"):
        ad = r.get("ad")
        cands = [c for c in x.cset.candidates if c.ad_id == ad]
        states = sorted({c.outcome.state.value for c in cands})
        met = bool(cands) and all(c.outcome.state is ValueState.MEASURED_ZERO for c in cands)
        x.add_case("followup_condition", Outcome.INFO, "followup_condition_met" if met else "followup_condition_not_met",
                   detail=f"follow-up test for {ad} only if its current cohort has a settled count of zero",
                   source_ids=(ad,), values=_vals(ad=ad, states=",".join(states) or "no_candidate", met=met))
    for r in x.qp.of("test_media_floor") + x.qp.of("test_media_offer"):
        x.add_case("test_parameters", Outcome.INFO, "test_media_floor",
                   values=_vals(per_arm_usd=r.get("per_arm"), setup_fee_usd=r.get("setup_fee")))
    refs = {f"{ref.kind}:{ref.ref_id}": ref for ref in x.ev.references}
    for r in x.qp.of("reference_extract"):
        did = r.get("delivery")
        ref = refs.get(f"delivery:{did}")
        x.add_case("reference_extract", Outcome.INFO, f"reference_{ref.status if ref else 'unknown'}",
                   detail="benchmark evidence only; never a funding gate", source_ids=(did,),
                   values=_vals(delivery=did, classification=ref.status if ref else "unknown"))


def _experiments(x: _Ctx, exps: Sequence[ComparisonAssessment]):
    by_delivery: Dict[str, List[ComparisonAssessment]] = {}
    for a in exps:
        for _, ids in a.arms:
            for d in ids:
                by_delivery.setdefault(d, []).append(a)
    for c in x.cset.candidates:
        grades = {a.comparison_id: a.causal_status for o in c.observations for a in by_delivery.get(o.delivery_id, ())}
        if not grades:
            continue
        linked = sorted(grades, key=_natural)
        x.add(c, "experiment_evidence", Outcome.INFO, "historical_performance_usable",
              detail="the delivery history is used as observed performance; a causal claim needs a reliable grade",
              source_ids=tuple(linked),
              values=_vals(causal_status=";".join(f"{k}:{v}" for k, v in sorted(grades.items()))))


def _unparsed(x: _Ctx):
    for a in x.qp.ambiguities:
        ids = set(a.referenced_ids)
        hit = [c for c in x.cset.candidates if c.ad_id in ids or c.scope_id in ids]
        if hit:
            for c in hit:
                x.add(c, "text_restriction", Outcome.HOLD, "unparsed_restriction", Certainty.AMBIGUOUS,
                      detail=a.sentence)
        else:
            x.add_case("text_restriction", Outcome.INFO, "unparsed_restriction_unattributed", Certainty.AMBIGUOUS,
                       detail=a.sentence)


# ---------------------------------------------------------------- entry points

def _caps(x: _Ctx):
    cands = x.cset.candidates
    x.caps.insert(0, Cap("budget", "budget", tuple(c.candidate_id for c in cands), money(x.req.budget_usd), (x.req.case_id,)))
    scopes = sorted({c.scope_id for c in cands}, key=_natural)
    for sid in scopes:
        members = [c for c in cands if c.scope_id == sid]
        if members[0].scope_cap_usd is not None:
            x.caps.append(Cap(f"scope:{sid}", "scope", tuple(c.candidate_id for c in members), members[0].scope_cap_usd,
                              (sid,)))
    for c in cands:
        if c.ad_limit and c.ad_limit.active_limit_id and c.ad_limit.max_spend_usd is not None:
            x.caps.append(Cap(f"ad_limit:{c.candidate_id}", "ad_limit", (c.candidate_id,), c.ad_limit.max_spend_usd,
                              (c.ad_limit.active_limit_id,)))


def _decide(cid: str, results: List[ConstraintResult]) -> CandidateDecision:
    fails = [r.reason for r in results if r.outcome is Outcome.FAIL]
    holds = [r.reason for r in results if r.outcome is Outcome.HOLD]
    if fails:
        verdict, primary = Verdict.REJECTED, fails[0]
    elif holds:
        verdict, primary = Verdict.HELD, holds[0]
    else:
        verdict, primary = Verdict.ELIGIBLE, None
    return CandidateDecision(cid, verdict, primary, tuple(fails + holds), tuple(results))


def evaluate(ds: Dataset, ev: CaseEvidence, cset: Optional[CandidateSet] = None) -> CaseConstraints:
    cset = cset or build_candidates(ev)
    qp = parse_question(ev.request.question)
    x = _Ctx(ds, ev, cset, qp)
    exps = assess_comparisons(ev)
    worst = _worst_case(x)
    block_opts: List[BookingOption] = []
    alt_opts: List[BookingOption] = []
    for c in cset.candidates:
        _eligibility(x, c)
        _scope_cap(x, c)
        _ad_limit(x, c, block_opts, alt_opts)
        _primary(x, c)
        _secondary(x, c, worst)
        _second_metric(x, c)
        _min_outcomes(x, c)
        _value_terms(x, c)
    _shared_caps(x)
    _structures(x, block_opts, alt_opts)
    _creative_text(x)
    _cross_checks(x)
    _parameters(x)
    _experiments(x, exps)
    _unparsed(x)
    _caps(x)
    decisions = tuple(_decide(c.candidate_id, x.results[c.candidate_id]) for c in cset.candidates)
    return CaseConstraints(ev.request.case_id, cset, decisions, tuple(x.caps), tuple(x.structures),
                           tuple(x.value_terms), tuple(x.case_results), exps, qp.ambiguities, qp)


def evaluate_case(ds: Dataset, case_id: str) -> CaseConstraints:
    return evaluate(ds, build_case_evidence(ds, case_id))
