"""D5: projected booking metrics, kept separate from historical actuals.

A projection exists only for a candidate that P1.2 recorded as a signed
fixed-price booking option (an indivisible block or a full-budget
alternative) and only under the projection rule the request states, as
P1.2 parsed it: ``floor(price * historical outcomes / historical spend)``.

* Every value has ``basis=PROJECTED`` and ``status=PROJECTED``; it is never
  described as a confirmed outcome and never replaces a historical field.
* Projected net value is a financial calculation at a defined boundary, so
  it is rounded with the P1.1 ``round_half_up`` (D1). It uses the same
  D6-checked net value per outcome as the historical net value.
* If the rule is unstated, the historical count is not settled or the spend
  is not positive, the projection is UNAVAILABLE with a reason (no guess).
"""
from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction
from typing import List, Optional, Tuple

from ..allocation.candidates import Candidate
from ..allocation.constraints import CaseConstraints
from .metric_types import Basis, BookingProjection, MetricStatus, MetricValue, Rounding, ValueState
from .rounding import financial

FLOOR_RULE = "floor(price * historical outcomes / historical spend)"
OUTCOMES_FORMULA = "floor(price_usd * qualifying_outcomes / spend_usd)"
NET_FORMULA = "projected_outcomes * net_value_per_outcome - price_usd"

ASSUMPTIONS = (
    "historical qualifying outcomes per historical ad dollar hold at the signed booking price",
    "whole outcomes only, rounded down, as the request states",
    "signed booking price as recorded in the active ad limit",
)
LIMITATIONS = (
    "forecast, not a confirmed outcome; the historical actual metrics are unchanged",
    "linear scaling of past delivery; saturation, audience overlap and timing effects are not modelled",
    "no uncertainty interval is stated by the source evidence",
)


def _unavailable(name: str, unit: str, reason: str, formula: str, inputs, sources, detail: str = "") -> MetricValue:
    return MetricValue(name, unit, Basis.PROJECTED, MetricStatus.UNAVAILABLE, ValueState.UNAVAILABLE, reason,
                       None, None, Rounding.NONE, formula, tuple(inputs), tuple(sources), ASSUMPTIONS, LIMITATIONS,
                       detail)


def project_bookings(cc: CaseConstraints, c: Candidate, net_per_outcome: Optional[Fraction],
                     net_reason: str, objective: str,
                     history_problem: Optional[str] = None) -> Tuple[BookingProjection, ...]:
    """Projections for every signed booking option of ``c`` (usually none or one)."""
    out: List[BookingProjection] = []
    for st in cc.structures:
        for opt in st.options:
            if opt.candidate_id != c.candidate_id:
                continue
            price = opt.price_usd
            src = tuple(dict.fromkeys(tuple(opt.source_ids) + tuple(o.outcome_source_id for o in c.observations
                                                                    if o.outcome_source_id)
                                      + tuple(o.delivery_id for o in c.observations)))
            q, spend = c.outcome.count, c.spend_usd
            inputs = [("price_usd", str(price)), ("qualifying_outcomes", str(q)), ("spend_usd", str(spend)),
                      ("rule", st.projection)]
            if history_problem:
                outcomes = _unavailable("projected_outcomes", "count", history_problem, OUTCOMES_FORMULA, inputs, src)
            elif st.projection != FLOOR_RULE:
                outcomes = _unavailable("projected_outcomes", "count", "projection_rule_unstated", OUTCOMES_FORMULA,
                                        inputs, src, "the request does not state how to project this booking")
            elif not c.outcome.state.settled or spend is None:
                outcomes = _unavailable("projected_outcomes", "count", f"historical_outcomes_{c.outcome.state.value}",
                                        OUTCOMES_FORMULA, inputs, src)
            elif spend <= 0:
                outcomes = _unavailable("projected_outcomes", "count", "nonpositive_historical_spend",
                                        OUTCOMES_FORMULA, inputs, src)
            else:
                exact = Fraction(price) * Fraction(q) / Fraction(spend)
                n = math.floor(exact)
                outcomes = MetricValue(
                    "projected_outcomes", "count", Basis.PROJECTED, MetricStatus.PROJECTED, ValueState.PROJECTED,
                    "projected_from_history", Fraction(n), Decimal(n), Rounding.INTEGER, OUTCOMES_FORMULA,
                    tuple(inputs) + (("unrounded", f"{exact.numerator}/{exact.denominator}"),), src,
                    ASSUMPTIONS, LIMITATIONS)
            net = None
            if objective == "net_value":
                ninputs = [("price_usd", str(price)), ("projected_outcomes", str(outcomes.reported)),
                           ("net_value_per_outcome", None if net_per_outcome is None else str(net_per_outcome))]
                ninputs = [(k, v) for k, v in ninputs if v is not None]
                if outcomes.status is not MetricStatus.PROJECTED:
                    net = _unavailable("projected_net_value", "USD", outcomes.reason, NET_FORMULA, ninputs, src)
                elif net_per_outcome is None:
                    net = _unavailable("projected_net_value", "USD", net_reason, NET_FORMULA, ninputs, src)
                else:
                    exact_net = outcomes.exact * net_per_outcome - Fraction(price)
                    net = MetricValue("projected_net_value", "USD", Basis.PROJECTED, MetricStatus.PROJECTED,
                                      ValueState.PROJECTED, "projected_from_history", exact_net,
                                      financial(exact_net), Rounding.FINANCIAL_HALF_UP, NET_FORMULA, tuple(ninputs),
                                      src, ASSUMPTIONS, LIMITATIONS)
            out.append(BookingProjection(st.kind, price, st.projection, outcomes, net, tuple(opt.source_ids)))
    return tuple(out)
