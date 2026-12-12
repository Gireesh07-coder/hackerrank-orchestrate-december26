"""Temporal evidence engine.

Pure functions that decide, for one decision date ``as_of``, which records are
visible, which record represents the current value of a series, and whether
that value is confirmed, pending or unavailable. Nothing reported after
``as_of`` may influence a resolved value; such records are only counted.

Rules (see code/case_intelligence.md):
  R2  visibility         record.reported_on <= as_of (inclusive)
  R1  outcome series     latest visible *qualifying* outcome record wins;
                         operational exports, dashboard placeholders, planning
                         attributions and provisional session counts never qualify
  R3  pending            count/numerator NULL -> PENDING (never zero); flag when it
                         settles after the decision deadline
  R4  limit history      a limit applies iff reported_on <= as_of AND
                         effective_on <= as_of; latest effective wins; published
                         but not yet effective limits are 'scheduled'
  R5  blocked capacity   active limit with max_spend 0 or remaining_capacity 0
"""
from __future__ import annotations

import datetime as _dt
import enum
import re
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple

from .records import AdLimit, OutcomeReport, SecondaryReport


class Status(str, enum.Enum):
    CONFIRMED = "confirmed"      # settled value visible at as_of (may be 0)
    PENDING = "pending"          # a visible report says the value is still expected
    UNAVAILABLE = "unavailable"  # no usable value at as_of (missing, zero denominator, ...)


# Measurement definitions that mark a record as NOT a qualifying outcome count,
# even when it sits at stage='outcome' with the success event. Each label is
# reported in the evidence so the exclusion is auditable.
NONQUALIFYING_DEFINITIONS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("operational_export", re.compile(r"\boperational dashboard export\b", re.I)),
    ("dashboard_placeholder", re.compile(r"\bdashboard placeholder\b", re.I)),
    ("planning_attribution", re.compile(r"\bplanning (attribution|deck)\b", re.I)),
    ("provisional_session_count", re.compile(r"\bprovisional browser-session\b", re.I)),
)


def visible(reported_on: _dt.date, as_of: _dt.date) -> bool:
    """R2: a record exists for the decision iff it was reported on or before as_of."""
    return reported_on <= as_of


def nonqualifying_reason(definition: Optional[str]) -> Optional[str]:
    if not definition:
        return None
    for label, rx in NONQUALIFYING_DEFINITIONS:
        if rx.search(definition):
            return label
    return None


def _latest(items, key=lambda r: (r.reported_on, r.report_id)):
    return max(items, key=key) if items else None


# --------------------------------------------------------------------------- outcomes
@dataclass(frozen=True)
class OutcomeResolution:
    delivery_id: str
    event: str
    status: Status
    count: Optional[int]                 # None unless CONFIRMED
    source_id: Optional[str]             # the record that determines the value
    reported_on: Optional[_dt.date]
    settles_on: Optional[_dt.date]       # only for PENDING
    measurement_definition: Optional[str]
    superseded_ids: Tuple[str, ...]      # earlier visible qualifying records replaced by source_id
    excluded: Tuple[Tuple[str, str], ...]  # (report_id, reason) visible but non-qualifying
    hidden_after_cutoff: int             # records for this series reported after as_of (values never read)
    reason: str

    @property
    def is_zero(self) -> bool:
        return self.status is Status.CONFIRMED and self.count == 0

    def settles_after(self, deadline: _dt.date) -> bool:
        return self.status is Status.PENDING and self.settles_on is not None and self.settles_on > deadline


def resolve_outcome(reports: Iterable[OutcomeReport], delivery_id: str, event: str,
                    as_of: _dt.date) -> OutcomeResolution:
    series = [r for r in reports if r.delivery_id == delivery_id and r.stage == "outcome" and r.event == event]
    vis = [r for r in series if visible(r.reported_on, as_of)]
    hidden = len(series) - len(vis)
    excluded, qualifying = [], []
    for r in vis:
        why = nonqualifying_reason(r.measurement_definition)
        (excluded.append((r.report_id, why)) if why else qualifying.append(r))
    excluded_t = tuple(sorted(excluded))
    if not qualifying:
        reason = "only_nonqualifying_records" if excluded else ("only_reported_after_cutoff" if hidden else "no_report")
        return OutcomeResolution(delivery_id, event, Status.UNAVAILABLE, None, None, None, None, None,
                                 (), excluded_t, hidden, reason)
    sel = _latest(qualifying)
    superseded = tuple(r.report_id for r in sorted(qualifying, key=lambda r: (r.reported_on, r.report_id)) if r is not sel)
    if sel.count is None:
        overdue = sel.settles_on is not None and sel.settles_on <= as_of
        return OutcomeResolution(delivery_id, event, Status.PENDING, None, sel.report_id, sel.reported_on,
                                 sel.settles_on, sel.measurement_definition, superseded, excluded_t, hidden,
                                 "pending_overdue_no_settled_report" if overdue else "pending")
    return OutcomeResolution(delivery_id, event, Status.CONFIRMED, sel.count, sel.report_id, sel.reported_on,
                             None, sel.measurement_definition, superseded, excluded_t, hidden,
                             "confirmed_zero" if sel.count == 0 else "confirmed")


# --------------------------------------------------------------------------- secondary metrics
@dataclass(frozen=True)
class SecondaryResolution:
    delivery_id: str
    metric: str
    status: Status
    numerator: Optional[int]
    denominator: Optional[int]           # known even while PENDING
    rate_pct: Optional[float]            # unrounded 100*num/den, only when CONFIRMED
    window_days: Optional[int]
    source_id: Optional[str]
    reported_on: Optional[_dt.date]
    settles_on: Optional[_dt.date]
    superseded_ids: Tuple[str, ...]
    hidden_after_cutoff: int
    latest_settled_id: Optional[str]     # most recent visible settled record (for "settled historical rate")
    latest_settled_rate_pct: Optional[float]
    reason: str

    def settles_after(self, deadline: _dt.date) -> bool:
        return self.status is Status.PENDING and self.settles_on is not None and self.settles_on > deadline


def _rate(num: Optional[int], den: Optional[int]) -> Optional[float]:
    if num is None or not den:
        return None
    return 100.0 * num / den


def resolve_secondary(reports: Iterable[SecondaryReport], delivery_id: str, metric: str,
                      as_of: _dt.date) -> SecondaryResolution:
    series = [r for r in reports if r.delivery_id == delivery_id and r.metric == metric]
    vis = sorted((r for r in series if visible(r.reported_on, as_of)), key=lambda r: (r.reported_on, r.report_id))
    hidden = len(series) - len(vis)
    if not vis:
        return SecondaryResolution(delivery_id, metric, Status.UNAVAILABLE, None, None, None, None, None, None,
                                   None, (), hidden, None, None,
                                   "only_reported_after_cutoff" if hidden else "no_report")
    sel = vis[-1]
    superseded = tuple(r.report_id for r in vis[:-1])
    settled = [r for r in vis if r.numerator is not None and r.denominator]
    ls = settled[-1] if settled else None
    ls_id, ls_rate = (ls.report_id, _rate(ls.numerator, ls.denominator)) if ls else (None, None)
    common = dict(delivery_id=delivery_id, metric=metric, window_days=sel.window_days, source_id=sel.report_id,
                  reported_on=sel.reported_on, superseded_ids=superseded, hidden_after_cutoff=hidden,
                  latest_settled_id=ls_id, latest_settled_rate_pct=ls_rate)
    if sel.numerator is None:
        overdue = sel.settles_on is not None and sel.settles_on <= as_of
        return SecondaryResolution(status=Status.PENDING, numerator=None, denominator=sel.denominator, rate_pct=None,
                                   settles_on=sel.settles_on,
                                   reason="pending_overdue_no_settled_report" if overdue else "pending", **common)
    if not sel.denominator:
        return SecondaryResolution(status=Status.UNAVAILABLE, numerator=sel.numerator, denominator=sel.denominator,
                                   rate_pct=None, settles_on=None, reason="zero_denominator", **common)
    return SecondaryResolution(status=Status.CONFIRMED, numerator=sel.numerator, denominator=sel.denominator,
                               rate_pct=_rate(sel.numerator, sel.denominator), settles_on=None,
                               reason="confirmed", **common)


# --------------------------------------------------------------------------- ad limits
@dataclass(frozen=True)
class LimitResolution:
    scope_id: str
    ad_id: str
    active: Optional[AdLimit]            # limit in force at as_of
    scheduled: Tuple[AdLimit, ...]       # published by as_of, effective later (next window, not for today)
    superseded: Tuple[AdLimit, ...]      # earlier effective limits replaced by `active`
    hidden_after_cutoff: int             # published after as_of (never read)

    @property
    def max_spend_usd(self) -> Optional[float]:
        return self.active.max_spend_usd if self.active else None

    @property
    def remaining_capacity(self) -> Optional[int]:
        return self.active.remaining_capacity if self.active else None

    @property
    def blocked(self) -> bool:
        """R5: an active zero-spend or zero-capacity limit blocks this pair today."""
        a = self.active
        return bool(a) and (a.max_spend_usd == 0 or a.remaining_capacity == 0)


def resolve_limits(limits: Iterable[AdLimit], scope_id: str, ad_id: str, as_of: _dt.date) -> LimitResolution:
    rows = [l for l in limits if l.scope_id == scope_id and l.ad_id == ad_id]
    published = [l for l in rows if visible(l.reported_on, as_of)]
    hidden = len(rows) - len(published)
    in_force = sorted((l for l in published if l.effective_on <= as_of),
                      key=lambda l: (l.effective_on, l.reported_on, l.limit_id))
    scheduled = tuple(sorted((l for l in published if l.effective_on > as_of),
                             key=lambda l: (l.effective_on, l.reported_on, l.limit_id)))
    active = in_force[-1] if in_force else None
    return LimitResolution(scope_id, ad_id, active, scheduled, tuple(in_force[:-1]), hidden)


# --------------------------------------------------------------------------- generic visibility filters
def visible_items(items: Sequence, as_of: _dt.date, attr: str = "reported_on") -> List:
    return [i for i in items if getattr(i, attr) <= as_of]
