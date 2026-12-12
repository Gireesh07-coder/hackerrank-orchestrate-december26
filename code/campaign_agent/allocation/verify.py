"""Independent feasibility and optimality verification for P1.3 results.

Takes only the P1.2 ``CaseConstraints`` (inputs) and an ``OptimizationResult``
(claim) and re-derives everything with its own code: it does not call the
optimizer, reuse its rates or trust its totals.

* Validity (hard): eligible-only funding, no duplicates, cent precision,
  budget and exact unallocated amount, every cap, whole-price booking options
  and exclusivity, positive-net requirement, per-allocation and total
  objective recomputed from candidate evidence, complete ledger.
* Optimality: an independent optimum is computed by enumerating option
  subsets and solving the continuous remainder with the exact rational LP
  (not greedy). A result marked optimal must match it exactly.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from .constraints import CaseConstraints, Verdict
from .lp import maximize
from .optimizer import OptimizationResult, SolveStatus

_OUTCOME = ("cost_per_outcome", "max_confirmed_outcomes")


@dataclass(frozen=True)
class VerificationReport:
    case_id: str
    ok: bool
    errors: Tuple[str, ...]
    checks: Tuple[str, ...]
    independent_optimum: Optional[Fraction]


def _per_dollar(cc: CaseConstraints, cid: str) -> Optional[Fraction]:
    c = {x.candidate_id: x for x in cc.candidates.candidates}[cid]
    q, s = c.outcome.count, c.spend_usd
    if q is None or s is None or s <= 0:
        return None
    outcomes_per_dollar = Fraction(q) / Fraction(s)
    if cc.candidates.objective in _OUTCOME:
        return outcomes_per_dollar
    vt = {v.candidate_id: v for v in cc.value_terms}.get(cid)
    if vt is None:
        return None
    return outcomes_per_dollar * (Fraction(vt.value_per_outcome_usd) - Fraction(vt.incentive_per_outcome_usd)) - 1


def _option_value(cc: CaseConstraints, cid: str, price: Decimal, projection: str) -> Optional[Fraction]:
    c = {x.candidate_id: x for x in cc.candidates.candidates}[cid]
    exact = Fraction(price) * Fraction(c.outcome.count) / Fraction(c.spend_usd)
    outcomes = Fraction(math.floor(exact)) if projection.startswith("floor(") else exact
    if cc.candidates.objective in _OUTCOME:
        return outcomes
    vt = {v.candidate_id: v for v in cc.value_terms}.get(cid)
    if vt is None:
        return None
    return outcomes * (Fraction(vt.value_per_outcome_usd) - Fraction(vt.incentive_per_outcome_usd)) - Fraction(price)


def independent_optimum(cc: CaseConstraints) -> Fraction:
    eligible = [d.candidate_id for d in cc.decisions if d.verdict is Verdict.ELIGIBLE]
    opt_meta = {}
    for si, st in enumerate(cc.structures):
        for o in st.options:
            if o.candidate_id in eligible:
                v = _option_value(cc, o.candidate_id, o.price_usd, st.projection)
                if v is not None:
                    opt_meta[o.candidate_id] = (si, o.price_usd, v, st.require_positive_net, st.at_most)
    cont = []
    for cid in eligible:
        if cid in opt_meta or any(cid in [o.candidate_id for o in st.options] for st in cc.structures):
            continue
        w = _per_dollar(cc, cid)
        if w is not None and w > 0:
            cont.append((cid, w))
    per_structure: Dict[int, List[str]] = {}
    for cid, (si, *_rest) in sorted(opt_meta.items()):
        per_structure.setdefault(si, []).append(cid)
    menus = []
    for si, ids in sorted(per_structure.items()):
        at_most = cc.structures[si].at_most
        menus.append([()] + [s for k in range(1, at_most + 1) for s in itertools.combinations(ids, k)])
    best = Fraction(0)
    for combo in itertools.product(*menus):
        chosen = [cid for part in combo for cid in part]
        if any(opt_meta[c][3] and opt_meta[c][2] <= 0 for c in chosen):
            continue
        rhs = []
        for cap in cc.caps:
            used = sum((opt_meta[c][1] for c in chosen if c in cap.members), Decimal(0))
            rhs.append(Fraction(cap.amount_usd - used))
        if any(v < 0 for v in rhs):
            continue
        fixed = sum((opt_meta[c][2] for c in chosen), Fraction(0))
        if cont:
            A = [[Fraction(int(cid in cap.members)) for cid, _ in cont] for cap in cc.caps]
            lp = maximize([w for _, w in cont], A, rhs).value
        else:
            lp = Fraction(0)
        best = max(best, fixed + lp)
    return best


def verify(cc: CaseConstraints, res: OptimizationResult) -> VerificationReport:
    errors: List[str] = []
    checks: List[str] = []
    verdict = {d.candidate_id: d.verdict for d in cc.decisions}
    alloc: Dict[str, Decimal] = {}

    # identity, duplicates, eligibility, precision
    for a in res.allocations:
        if a.candidate_id in alloc:
            errors.append(f"duplicate_allocation:{a.candidate_id}")
        alloc[a.candidate_id] = alloc.get(a.candidate_id, Decimal(0)) + a.amount_usd
        if verdict.get(a.candidate_id) is not Verdict.ELIGIBLE:
            errors.append(f"funded_non_eligible:{a.candidate_id}:{verdict.get(a.candidate_id)}")
        if a.amount_usd <= 0:
            errors.append(f"nonpositive_allocation:{a.candidate_id}")
        if a.amount_usd != a.amount_usd.quantize(Decimal("0.01")):
            errors.append(f"sub_cent_allocation:{a.candidate_id}:{a.amount_usd}")
    checks.append("eligibility_and_identity")

    # budget and exact unallocated
    budget = Decimal(str(cc.candidates.budget_usd))
    total = sum(alloc.values(), Decimal(0))
    if total > budget:
        errors.append(f"over_budget:{total}>{budget}")
    if res.allocated_usd != total:
        errors.append(f"allocated_total_mismatch:{res.allocated_usd}!={total}")
    if res.unallocated_usd != budget - total or res.unallocated_usd < 0:
        errors.append(f"unallocated_mismatch:{res.unallocated_usd}!={budget - total}")
    checks.append("budget_and_unallocated")

    # caps
    for cap in cc.caps:
        used = sum((v for cid, v in alloc.items() if cid in cap.members), Decimal(0))
        if used > cap.amount_usd:
            errors.append(f"cap_exceeded:{cap.cap_id}:{used}>{cap.amount_usd}")
    checks.append("caps")

    # booking options: whole price, exclusivity, positive net
    objective_recalc = Fraction(0)
    in_structure = set()
    for st in cc.structures:
        bought = []
        for o in st.options:
            in_structure.add(o.candidate_id)
            amt = alloc.get(o.candidate_id)
            if amt is None:
                continue
            if amt != o.price_usd:
                errors.append(f"partial_or_wrong_booking:{o.candidate_id}:{amt}!={o.price_usd}")
            bought.append(o.candidate_id)
            v = _option_value(cc, o.candidate_id, o.price_usd, st.projection)
            if v is None:
                errors.append(f"option_value_unavailable:{o.candidate_id}")
                continue
            if st.require_positive_net and v <= 0:
                errors.append(f"nonpositive_option_bought:{o.candidate_id}")
            objective_recalc += v
        if len(bought) > st.at_most:
            errors.append(f"too_many_options:{st.kind}:{bought}")
    checks.append("booking_options")

    # continuous objective
    for cid, amt in alloc.items():
        if cid in in_structure:
            continue
        w = _per_dollar(cc, cid)
        if w is None:
            errors.append(f"objective_unavailable:{cid}")
            continue
        if w <= 0:
            errors.append(f"nonpositive_rate_funded:{cid}")
        objective_recalc += w * Fraction(amt)
    if objective_recalc != res.objective_value:
        errors.append(f"objective_mismatch:{res.objective_value}!={objective_recalc}")
    for a in res.allocations:
        if a.candidate_id in in_structure:
            continue
        w = _per_dollar(cc, a.candidate_id)
        if w is not None and a.objective_contribution != w * Fraction(a.amount_usd):
            errors.append(f"contribution_mismatch:{a.candidate_id}")
    checks.append("objective_recomputed")

    # ledger completeness and consistency with P1.2
    led = {e.candidate_id: e for e in res.ledger}
    if sorted(led) != sorted(verdict) or len(res.ledger) != len(verdict):
        errors.append("ledger_incomplete_or_duplicated")
    for cid, v in verdict.items():
        e = led.get(cid)
        if e is None:
            continue
        if v is Verdict.REJECTED and e.status != "rejected":
            errors.append(f"ledger_hides_rejection:{cid}")
        if v is Verdict.HELD and e.status != "held":
            errors.append(f"ledger_hides_hold:{cid}")
        if (e.status == "funded") != (cid in alloc):
            errors.append(f"ledger_funding_mismatch:{cid}")
        if e.status != "funded" and not e.reasons:
            errors.append(f"ledger_missing_reason:{cid}")
    checks.append("ledger")

    # optimality
    opt = independent_optimum(cc)
    if res.objective_value > opt:
        errors.append(f"objective_exceeds_independent_optimum:{res.objective_value}>{opt}")
    if res.status is SolveStatus.OPTIMAL and res.objective_value != opt:
        errors.append(f"claimed_optimal_but_below_optimum:{res.objective_value}<{opt}")
    checks.append("optimality")
    return VerificationReport(res.case_id, not errors, tuple(errors), tuple(checks), opt)
