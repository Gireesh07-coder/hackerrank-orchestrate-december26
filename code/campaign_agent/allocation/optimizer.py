"""P1.3 deterministic allocation optimizer.

Input is the P1.2 ``CaseConstraints`` (the only authority on eligibility).
Only ELIGIBLE candidates enter; REJECTED and HELD candidates are listed in
the ledger with their P1.2 reasons and are never funded.

Model (architecture §2.4/§2.5):

* Continuous items: every eligible candidate that is not a signed booking
  option. Funding ``x`` dollars earns ``rate * x``, where
    - cost_per_outcome / max_confirmed_outcomes: rate = outcomes / spend
      (expected qualifying outcomes per dollar; maximizing their total is
      the same as buying at the lowest cost per outcome);
    - net_value: rate = (outcomes / spend) * net_per_outcome - 1
      (value of the outcomes minus the media dollars), using P1.2 value
      terms only. Items with rate <= 0 are never funded.
* Fixed options: signed booking structures from P1.2 (indivisible blocks,
  full-budget alternatives). An option is bought whole at its price or not
  at all; at most ``at_most`` options per structure. Its value is the
  projected count floor(price * outcomes / spend) (the rule the question
  states), times net per outcome minus price for net_value.
* Caps: budget, scope caps, active ad limits and shared caps from P1.2.

Search: every admissible selection of fixed options is enumerated
(at most 3 per structure in this dataset, so <= a few selections); for each,
the continuous remainder is solved by greedy-by-rate on the residual caps.
Greedy is optimal when the cap family is laminar (a polymatroid with
non-negative weights); laminarity is checked per case. If it is not
laminar, the remainder is solved with the exact rational LP in ``lp.py``.
Anything that cannot be proven optimal gets status ``not_proven``.

Tie-break (documented, not a business rule): higher objective, then lower
total spend, then candidate order (P1.1 natural order). Ties are recorded.
"""
from __future__ import annotations

import enum
import hashlib
import itertools
import json
import math
from dataclasses import asdict, dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

from .candidates import Candidate, _jsonable
from .constraints import BookingStructure, CaseConstraints, Certainty, Verdict
from .lp import maximize
from .numeric import round_half_up

OUTCOME_OBJECTIVES = ("cost_per_outcome", "max_confirmed_outcomes")
SUPPORTED_OBJECTIVES = OUTCOME_OBJECTIVES + ("net_value",)
MAX_SELECTIONS = 4096


class SolveStatus(str, enum.Enum):
    OPTIMAL = "optimal"
    NOT_PROVEN = "not_proven"


@dataclass(frozen=True)
class Allocation:
    candidate_id: str
    amount_usd: Decimal
    mode: str                          # continuous | indivisible_blocks | full_budget_alternatives
    rate_per_usd: Optional[Fraction]   # continuous items
    projected_outcomes: Optional[int]  # fixed options
    objective_contribution: Fraction
    binding_caps: Tuple[str, ...]
    source_ids: Tuple[str, ...]


@dataclass(frozen=True)
class LedgerEntry:
    candidate_id: str
    status: str                        # funded | rejected | held | nonpositive_value | option_not_selected | no_room
    reasons: Tuple[str, ...]
    detail: str = ""


@dataclass(frozen=True)
class OptimizationResult:
    case_id: str
    objective: str
    objective_unit: str
    status: SolveStatus
    proof: str
    budget_usd: Decimal
    allocations: Tuple[Allocation, ...]
    allocated_usd: Decimal
    unallocated_usd: Decimal
    objective_value: Fraction
    objective_value_rounded: Decimal
    unallocated_reasons: Tuple[str, ...]
    ledger: Tuple[LedgerEntry, ...]
    selections_evaluated: int
    ties: Tuple[str, ...]
    open_ambiguities: Tuple[str, ...]
    notes: Tuple[str, ...]

    def allocation(self, candidate_id: str) -> Decimal:
        return sum((a.amount_usd for a in self.allocations if a.candidate_id == candidate_id), Decimal(0))

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))

    def digest(self) -> str:
        blob = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- problem construction

@dataclass(frozen=True)
class _Item:
    candidate_id: str
    order: int
    rate: Fraction


@dataclass(frozen=True)
class _Option:
    structure: int
    candidate_id: str
    order: int
    price: Decimal
    projected: Optional[int]
    value: Fraction
    require_positive: bool
    mode: str


@dataclass(frozen=True)
class _CapRow:
    cap_id: str
    members: FrozenSet[str]
    amount: Decimal


def _outcome_rate(c: Candidate) -> Fraction:
    return Fraction(c.outcome.count) / Fraction(c.spend_usd)


def is_laminar(sets: Sequence[FrozenSet[str]]) -> bool:
    for a, b in itertools.combinations(sets, 2):
        if a & b and not (a <= b or b <= a):
            return False
    return True


def _source_ids(c: Candidate) -> Tuple[str, ...]:
    ids = [c.candidate_id]
    for ob in c.observations:
        ids += [ob.delivery_id] + [s for s in (ob.outcome_source_id, ob.secondary_source_id) if s]
    if c.ad_limit and c.ad_limit.active_limit_id:
        ids.append(c.ad_limit.active_limit_id)
    return tuple(dict.fromkeys(ids))


class _Problem:
    def __init__(self, cc: CaseConstraints):
        self.cc = cc
        self.objective = cc.candidates.objective
        self.budget = next(k.amount_usd for k in cc.caps if k.kind == "budget")
        self.cands: Dict[str, Candidate] = {c.candidate_id: c for c in cc.candidates.candidates}
        self.order = {c.candidate_id: i for i, c in enumerate(cc.candidates.candidates)}
        self.caps = tuple(_CapRow(k.cap_id, frozenset(k.members), k.amount_usd) for k in cc.caps)
        self.values = {v.candidate_id: v for v in cc.value_terms}
        self.ledger: Dict[str, LedgerEntry] = {}
        self.notes: List[str] = []
        self.items: List[_Item] = []
        self.options: List[_Option] = []

        option_of: Dict[str, Tuple[int, BookingStructure]] = {}
        for si, st in enumerate(cc.structures):
            for o in st.options:
                option_of[o.candidate_id] = (si, st)

        for d in cc.decisions:
            cid = d.candidate_id
            if d.verdict is Verdict.REJECTED:
                self.ledger[cid] = LedgerEntry(cid, "rejected", d.reasons)
                continue
            if d.verdict is Verdict.HELD:
                self.ledger[cid] = LedgerEntry(cid, "held", d.reasons)
                continue
            c = self.cands[cid]
            per_outcome = self._per_outcome(cid)
            if per_outcome is None:
                self.ledger[cid] = LedgerEntry(cid, "held", ("value_terms_missing",),
                                               "net_value objective without value terms for this candidate")
                continue
            if cid in option_of:
                si, st = option_of[cid]
                opt = next(o for o in st.options if o.candidate_id == cid)
                exact = Fraction(opt.price_usd) * _outcome_rate(c)
                if st.projection.startswith("floor("):
                    projected: Optional[int] = math.floor(exact)
                    outcomes = Fraction(projected)
                else:
                    projected, outcomes = None, exact
                    self.notes.append(f"{cid}: projection rule unstated; exact expected outcomes used")
                value = outcomes if per_outcome is True else outcomes * per_outcome - Fraction(opt.price_usd)
                self.options.append(_Option(si, cid, self.order[cid], opt.price_usd, projected, value,
                                            st.require_positive_net, st.kind))
                continue
            rate = _outcome_rate(c) if per_outcome is True else _outcome_rate(c) * per_outcome - 1
            if rate <= 0:
                self.ledger[cid] = LedgerEntry(cid, "nonpositive_value", ("nonpositive_value",),
                                               f"net value per media dollar {rate} <= 0")
                continue
            self.items.append(_Item(cid, self.order[cid], rate))
        self.items.sort(key=lambda it: (-it.rate, it.order))

    def _per_outcome(self, cid):
        """True for outcome objectives; Fraction net value per outcome for net_value; None if missing."""
        if self.objective in OUTCOME_OBJECTIVES:
            return True
        vt = self.values.get(cid)
        return None if vt is None else Fraction(vt.net_per_outcome_usd)


# ---------------------------------------------------------------- continuous solve

def _greedy(items: Sequence[_Item], caps: Sequence[_CapRow], room: Dict[str, Decimal]):
    room = dict(room)
    out: List[Tuple[_Item, Decimal, Tuple[str, ...]]] = []
    for it in items:
        mine = [k for k in caps if it.candidate_id in k.members]
        amt = min(room[k.cap_id] for k in mine)
        if amt <= 0:
            out.append((it, Decimal(0), tuple(k.cap_id for k in mine if room[k.cap_id] <= 0)))
            continue
        binding = tuple(k.cap_id for k in mine if room[k.cap_id] == amt)
        for k in mine:
            room[k.cap_id] -= amt
        out.append((it, amt, binding))
    return out, room


def _lp(items: Sequence[_Item], caps: Sequence[_CapRow], room: Dict[str, Decimal]):
    A = [[Fraction(int(it.candidate_id in k.members)) for it in items] for k in caps]
    b = [Fraction(room[k.cap_id]) for k in caps]
    res = maximize([it.rate for it in items], A, b)
    out, ok = [], True
    left = dict(room)
    for it, x in zip(items, res.x):
        if (x * 100).denominator != 1:
            ok = False
        amt = Decimal(x.numerator) / Decimal(x.denominator) if ok else Decimal(0)
        mine = [k for k in caps if it.candidate_id in k.members]
        for k in mine:
            left[k.cap_id] -= amt
        binding = tuple(k.cap_id for k in mine if left[k.cap_id] == 0)
        out.append((it, amt, binding))
    return out, left, ok


# ---------------------------------------------------------------- search

def optimize(cc: CaseConstraints) -> OptimizationResult:
    p = _Problem(cc)
    objective = p.objective
    unit = "net_value_usd" if objective == "net_value" else "expected_qualifying_outcomes"
    open_amb = tuple(a.sentence for a in cc.ambiguities) + tuple(
        f"{r.constraint}:{r.reason}" for r in cc.case_results if r.certainty is Certainty.AMBIGUOUS)
    if objective not in SUPPORTED_OBJECTIVES:
        return _empty(cc, p, unit, SolveStatus.NOT_PROVEN, "unsupported_objective", open_amb, 0)

    laminar = is_laminar([k.members for k in p.caps])
    by_structure: Dict[int, List[_Option]] = {}
    for o in p.options:
        by_structure.setdefault(o.structure, []).append(o)
    choices_per_structure = []
    for si in sorted(by_structure):
        opts = sorted(by_structure[si], key=lambda o: o.order)
        at_most = cc.structures[si].at_most
        sub = [()]
        for k in range(1, min(at_most, len(opts)) + 1):
            sub += list(itertools.combinations(opts, k))
        choices_per_structure.append(sub)
    n_sel = 1
    for sub in choices_per_structure:
        n_sel *= len(sub)
    if n_sel > MAX_SELECTIONS:
        return _empty(cc, p, unit, SolveStatus.NOT_PROVEN, f"enumeration_bound_exceeded:{n_sel}", open_amb, 0)

    best = None
    evaluated = 0
    all_keys = []
    proof_ok = True
    for combo in itertools.product(*choices_per_structure):
        chosen: Tuple[_Option, ...] = tuple(o for part in combo for o in part)
        evaluated += 1
        if len({o.candidate_id for o in chosen}) != len(chosen):
            continue
        if any(o.require_positive and o.value <= 0 for o in chosen):
            continue
        room = {k.cap_id: k.amount for k in p.caps}
        feasible = True
        for o in chosen:
            for k in p.caps:
                if o.candidate_id in k.members:
                    room[k.cap_id] -= o.price
        if any(v < 0 for v in room.values()):
            feasible = False
        if not feasible:
            continue
        if laminar:
            cont, left = _greedy(p.items, p.caps, room)
            exact = True
        else:
            cont, left, exact = _lp(p.items, p.caps, room)
            proof_ok = proof_ok and exact
        value = sum((o.value for o in chosen), Fraction(0)) + sum(
            (it.rate * Fraction(amt) for it, amt, _ in cont), Fraction(0))
        spend = sum((o.price for o in chosen), Decimal(0)) + sum((amt for _, amt, _ in cont), Decimal(0))
        signature = tuple(sorted(o.order for o in chosen))
        key = (-value, spend, signature)
        all_keys.append((key, chosen))
        if best is None or key < best[0]:
            best = (key, chosen, cont, left)

    ties = []
    key, chosen, cont, left = best
    for k2, ch2 in all_keys:
        if k2 != key and k2[0] == key[0]:
            ties.append("equal objective with options [" + ",".join(o.candidate_id for o in ch2) + "]; "
                        "chose lower spend / candidate order")
    for a, b in zip(p.items, p.items[1:]):
        amt = {it.candidate_id: x for it, x, _ in cont}
        if a.rate == b.rate and amt[a.candidate_id] > 0 and any(
                a.candidate_id in k.members and b.candidate_id in k.members and left[k.cap_id] == 0 for k in p.caps):
            ties.append(f"equal rate {a.candidate_id} / {b.candidate_id}; shared room given by candidate order")

    allocations: List[Allocation] = []
    for o in chosen:
        c = p.cands[o.candidate_id]
        st_src = tuple(s for s in cc.structures[o.structure].options if s.candidate_id == o.candidate_id)[0].source_ids
        allocations.append(Allocation(o.candidate_id, o.price, o.mode, None, o.projected, o.value, ("fixed_option",),
                                      tuple(dict.fromkeys(_source_ids(c) + st_src))))
    for it, amt, binding in cont:
        if amt > 0:
            allocations.append(Allocation(it.candidate_id, amt, "continuous", it.rate, None,
                                          it.rate * Fraction(amt), binding, _source_ids(p.cands[it.candidate_id])))
        else:
            p.ledger[it.candidate_id] = LedgerEntry(it.candidate_id, "no_room", ("no_room",),
                                                    "caps exhausted by higher-ranked items: " + ",".join(binding))
    allocations.sort(key=lambda a: p.order[a.candidate_id])
    chosen_ids = {o.candidate_id for o in chosen}
    for o in p.options:
        if o.candidate_id not in chosen_ids:
            why = "nonpositive_value" if o.value <= 0 else "option_not_selected"
            p.ledger[o.candidate_id] = LedgerEntry(o.candidate_id, "option_not_selected", (why,),
                                                   f"option value {o.value} vs selected plan")
    for a in allocations:
        p.ledger[a.candidate_id] = LedgerEntry(a.candidate_id, "funded", ())

    allocated = sum((a.amount_usd for a in allocations), Decimal(0))
    unallocated = p.budget - allocated
    value = -key[0]
    reasons = _unallocated_reasons(p, allocations, chosen, left, unallocated)
    status = SolveStatus.OPTIMAL if proof_ok else SolveStatus.NOT_PROVEN
    proof = ("enumerated_options+laminar_greedy" if laminar else "enumerated_options+exact_lp") if proof_ok \
        else "lp_solution_not_representable_in_cents"
    ledger = tuple(p.ledger[c.candidate_id] for c in cc.candidates.candidates)
    return OptimizationResult(cc.case_id, objective, unit, status, proof, p.budget, tuple(allocations), allocated,
                              unallocated, value, round_half_up(value, 2), reasons, ledger, evaluated,
                              tuple(dict.fromkeys(ties)), open_amb, tuple(p.notes))


def _unallocated_reasons(p: _Problem, allocations, chosen, left, unallocated) -> Tuple[str, ...]:
    if unallocated == 0:
        return ()
    out = []
    if not p.items and not p.options:
        statuses = sorted({e.status for e in p.ledger.values()})
        out.append("no_fundable_candidate:" + ",".join(statuses))
    if chosen:
        out.append("discrete_remainder")
    if p.options and not chosen:
        out.append("no_option_improves_objective")
    exhausted = sorted({k.cap_id for k in p.caps for it in p.items if it.candidate_id in k.members
                        and left[k.cap_id] == 0 and k.cap_id != "budget"})
    if p.items and exhausted:
        out.append("caps_bound:" + ",".join(exhausted))
    if any(e.status == "nonpositive_value" for e in p.ledger.values()):
        out.append("nonpositive_value")
    blocked = sorted(e.status for e in p.ledger.values() if e.status in ("rejected", "held"))
    if blocked:
        out.append("unfundable_candidates:" + ",".join(f"{k}={blocked.count(k)}" for k in sorted(set(blocked))))
    return tuple(out) or ("unexplained",)


def _empty(cc, p, unit, status, proof, open_amb, evaluated):
    ledger = tuple(p.ledger.get(c.candidate_id, LedgerEntry(c.candidate_id, "not_evaluated", (proof,)))
                   for c in cc.candidates.candidates)
    return OptimizationResult(cc.case_id, p.objective, unit, status, proof, p.budget, (), Decimal(0), p.budget,
                              Fraction(0), Decimal("0.00"), (proof,), ledger, evaluated, (), open_amb, tuple(p.notes))
