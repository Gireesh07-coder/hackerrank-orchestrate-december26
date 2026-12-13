"""Independent validation of P2.2 comparison analyses.

Everything below is recomputed from the raw ``Dataset`` rows with this
module's own code. It does not call ``comparisons.py`` helpers, P1.1
aggregation, the P0 resolvers or the P2.1 engine:

* visible and hidden comparisons at ``as_of``, each arm's delivery IDs,
  roles and orientation;
* per delivery: spend, governing qualifying outcomes, cost per outcome, the
  primary metric, secondary numerator / denominator / rate, and the limit
  status on the exact rate;
* per combined arm: the same figures pooled, small-sample cautions;
* combinability, the claim level and its lowering rules;
* every observed difference: outcome difference, the oriented lift and its
  suppression, exact CPO difference, secondary percentage points, net value
  and the leading arm's outcome advantage;
* rounding (exact ``round(Fraction, 2)``);
* the finding text: each supported arm and delivery figure, limit status,
  pending dates and the deadline note, the advantage sentence, two-decimal
  money, grade wording and banned causal verbs;
* catalog facts and played windows against the ``ads`` and
  ``video_segment_metrics`` records (segments reported after the cutoff
  excluded), and the catalog-derived varied elements;
* held-fixed items against the recorded text;
* evidence references: they resolve to real records, used records are
  visible at the cutoff, and every governing record is cited;
* the contract view serialises to JSON with its reported digits intact.

Shared authoritative rules (deliberately not re-derived; documented here):

1. The P1.2 grade, its reasons and the pooling verdict (``cc.experiments``)
   are authoritative by the approved Q5 decision. The validator checks the
   analysis carries them unchanged and recomputes everything that follows.
2. The R1 list of non-qualifying measurement definitions
   (``temporal.nonqualifying_reason``), shared with P0 and the P2.1 validator.
3. The D6 value term when it comes from limit text or the question (not the
   request's ``outcome_value_usd``): its per-outcome amount is read from the
   arm's cited inputs. The P2.1 validator checks that term against its source
   text. Net value itself is recomputed here from raw outcomes and spend.
4. The claim-level policy (the grade's level, lowered only by a missing arm,
   unequal spend or an arm that cannot be combined) is the approved
   specification. It is written out separately here, not imported.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from ..allocation.constraints import CaseConstraints
from ..dataset import Dataset
from ..temporal import nonqualifying_reason
from .comparison_types import CaseComparisons, ComparisonAnalysis
from .metric_types import MetricStatus

_GRADE_LEVEL = {"reliable": 5, "confounded": 4, "treatment_unverified": 3, "assignment_unverified": 3,
                "incomplete": 2, "contaminated": 1}
_LEVEL_NAME = {0: "no_comparison", 1: "raw_numbers_only", 2: "settled_parts_only", 3: "descriptive_only",
               4: "as_tested_only", 5: "single_element_credit"}
_CAUSAL = re.compile(r"\b(cause[sd]?|causing|drove|drive[sn]?|driving|prove[sdn]?|proving)\b", re.I)
_ROLE_SENTENCE = re.compile(r"This is the [^.“”]*?\b(control|treatment)\b")
_DEFERS = re.compile(r"Use the (?:served )?ad catalog")
_HELD_LIST = re.compile(r"(?:shared|^Same|settings:|conditions were|test kept) (.+?)(?: fixed)?\.(?:\s|$)")
_TABLE_ATTR = {"marketing_requests": "requests", "case_scopes": "scopes", "delivery_report": "deliveries",
               "outcome_reports": "outcomes", "secondary_reports": "secondaries", "ad_limits": "limits",
               "ads": "ads", "video_segment_metrics": "segments"}


@dataclass(frozen=True)
class ComparisonValidationReport:
    case_id: str
    ok: bool
    errors: Tuple[str, ...]
    checks: int


class _V:
    def __init__(self):
        self.errors: List[str] = []
        self.checks = 0

    def eq(self, what, got, want):
        self.checks += 1
        if got != want:
            self.errors.append(f"{what}: got {got!r}, expected {want!r}")

    def true(self, what, cond):
        self.checks += 1
        if not cond:
            self.errors.append(what)


# ---------------------------------------------------------------- own arithmetic and formatting

def _r2(x: Fraction) -> Decimal:
    r = round(Fraction(x), 2)
    return (Decimal(r.numerator) / Decimal(r.denominator)).quantize(Decimal("0.01"))


def _money(x) -> Decimal:
    return Decimal(repr(x)) if isinstance(x, float) else Decimal(x)


def _usd(x) -> str:
    return f"${_r2(Fraction(x))}"


def _pct(x: Fraction) -> str:
    return format(_r2(x).normalize(), "f")


def _plain(x) -> str:
    return format(_money(x).normalize(), "f")


def _latest(rows, as_of):
    vis = [r for r in rows if r.reported_on <= as_of]
    return max(vis, key=lambda r: (r.reported_on, r.report_id)) if vis else None


def _raw_delivery(ds: Dataset, did: str, req) -> dict:
    d = ds.deliveries[did]
    o = _latest([r for r in ds.outcomes_by_delivery.get(did, []) if r.stage == "outcome"
                 and r.event == req.success_event and nonqualifying_reason(r.measurement_definition) is None],
                req.as_of)
    s = _latest([r for r in ds.secondaries_by_delivery.get(did, []) if r.metric == req.secondary_metric], req.as_of)
    q_state = "unavailable" if o is None else ("pending" if o.count is None else "confirmed")
    if s is None:
        s_state = "unavailable"
    elif s.numerator is None:
        s_state = "pending"
    elif not s.denominator:
        s_state = "unavailable"
    else:
        s_state = "confirmed"
    spend = Fraction(_money(d.spend_usd))
    q = o.count if q_state == "confirmed" else None
    n = s.numerator if s_state == "confirmed" else None
    den = s.denominator if s is not None else None
    rate = Fraction(100 * n, den) if s_state == "confirmed" else None
    return dict(spend=spend, q_state=q_state, q=q, o=o, s=s, s_state=s_state, n=n, d=den, rate=rate,
                cpo=spend / q if q else None, scope=d.scope_id, date=d.delivery_date, ad=d.ad_id,
                q_due=o.settles_on if q_state == "pending" else None,
                s_due=s.settles_on if s_state == "pending" else None)


def _meets(rate: Optional[Fraction], req) -> Optional[bool]:
    if rate is None:
        return None
    limit = Fraction(_money(req.secondary_limit_pct))
    return rate <= limit if req.secondary_operator == "<=" else rate >= limit


def _per_outcome(req, inputs) -> Optional[Fraction]:
    """D6 per-outcome value: the request's own value, or (shared rule 3) the cited term."""
    inc = Fraction(_money(req.incentive_cost_usd)) if req.incentive_cost_usd else Fraction(0)
    if req.outcome_value_usd is not None:
        return Fraction(_money(req.outcome_value_usd)) if not inc else None
    inp = dict(inputs)
    if "net_value_per_outcome" in inp:
        return Fraction(Decimal(inp["net_value_per_outcome"]))
    return None


def _raw_candidates(ds: Dataset, case_id: str) -> Dict[frozenset, Tuple[str, str]]:
    """Delivery set -> (ad, scope) for each eligible-scope campaign-ad pair visible at as_of."""
    req = ds.requests[case_id]
    camp = {a.ad_id for a in ds.ads_by_campaign.get(req.campaign_id, []) if a.ad_source == "campaign"}
    groups: Dict[Tuple[str, str], List[str]] = {}
    for sc in ds.scopes_by_case.get(case_id, []):
        if not sc.eligible:
            continue
        for d in ds.deliveries_by_scope.get(sc.scope_id, []):
            if d.delivery_date <= req.as_of and d.ad_id in camp:
                groups.setdefault((d.ad_id, sc.scope_id), []).append(d.delivery_id)
    return {frozenset(v): k for k, v in groups.items()}


def _visible_comparisons(ds: Dataset, case_id: str) -> Tuple[Dict[str, Dict[str, Tuple[str, ...]]], int]:
    req = ds.requests[case_id]
    dids = {d.delivery_id for sc in ds.scopes_by_case.get(case_id, [])
            for d in ds.deliveries_by_scope.get(sc.scope_id, []) if d.delivery_date <= req.as_of}
    cids = sorted({r.comparison_id for did in dids for r in ds.ab_rows_by_delivery.get(did, [])})
    out, hidden = {}, 0
    for cid in cids:
        rows = ds.ab_rows_by_comparison[cid]
        if any(r.reported_on > req.as_of for r in rows):
            hidden += 1
            continue
        arms: Dict[str, set] = {}
        for r in rows:
            arms.setdefault(r.arm_id, set()).add(r.delivery_id)
        out[cid] = {a: tuple(sorted(v)) for a, v in arms.items()}
    return out, hidden


# ---------------------------------------------------------------- one comparison

def _check_metric(v: _V, where: str, m, status: str, exact):
    v.eq(f"{where} status", m.status.value, status)
    v.eq(f"{where} exact", m.exact, exact)
    if exact is not None and m.unit != "count":
        v.eq(f"{where} rounding", m.reported, _r2(exact))


def _figure_tokens(spend, q, q_state, cpo, rate, n, den, meets, req, due_q, due_s) -> List[str]:
    toks = [_usd(spend)]
    if q_state == "confirmed":
        toks.append(f" {q} qualifying outcomes")
        if cpo is not None:
            toks.append(f"{_usd(cpo)} each")
    elif q_state == "pending" and due_q:
        toks.append(f"qualifying outcomes pending until {due_q.isoformat()}")
    if rate is not None:
        toks.append(f"{_pct(rate)}% ({n}/{den})")
        toks.append(f"{'met' if meets else 'missed'} the {_plain(req.secondary_limit_pct)}% limit")
    elif due_s:
        toks.append(f"pending until {due_s.isoformat()}")
    return toks


def _check_one(v: _V, ds: Dataset, x: ComparisonAnalysis, arms_raw: Dict[str, Tuple[str, ...]], p12,
               cands: Dict[frozenset, Tuple[str, str]]):
    req = ds.requests[x.case_id]
    w = x.comparison_id
    v.eq(f"{w}: status", x.status, "analyzed")
    v.eq(f"{w}: arms", {a.arm_id: tuple(sorted(a.delivery_ids)) for a in x.arms}, arms_raw)
    v.eq(f"{w}: grade is the P1.2 grade", (x.grade, x.grade_reasons), (p12.causal_status, p12.reasons))
    rows = ds.ab_rows_by_comparison[w]
    text = " ".join(r.changed_element for r in rows)

    # roles and orientation
    found = {}
    for r in rows:
        m = _ROLE_SENTENCE.search(r.changed_element)
        if m:
            found[r.arm_id] = m.group(1)
        elif "The incumbent retains the original first sentence." in r.changed_element:
            found[r.arm_id] = "control"
        elif re.search(r"The caption adds “[^”]*” before the original first sentence\.", r.changed_element):
            found[r.arm_id] = "treatment"
    labelled = len(arms_raw) == 2 and sorted(found.get(a, "") for a in arms_raw) == ["control", "treatment"]
    for a in x.arms:
        v.eq(f"{w}.{a.arm_id}: role", a.role, found[a.arm_id] if labelled else "unlabelled")
    if labelled:
        ref_id = next(a for a in arms_raw if found[a] == "control")
        v.eq(f"{w}: orientation", (x.orientation, x.reference_arm), ("control_to_treatment", ref_id))
    else:
        ref_id = sorted(arms_raw)[0]
        v.eq(f"{w}: orientation", (x.orientation, x.reference_arm), ("arm_01_to_arm_02", ref_id))

    # per delivery, from raw rows
    raw = {a: [(_raw_delivery(ds, d, req), d) for d in ids if d in ds.deliveries] for a, ids in arms_raw.items()}
    totals = {a: sum((r["spend"] for r, _ in lst), Fraction(0)) for a, lst in raw.items()}
    two = len(arms_raw) == 2
    spend_equal = two and len(set(totals.values())) == 1
    v.eq(f"{w}: equal_spend check", next(c.result for c in x.checks if c.name == "equal_spend"),
         "pass" if spend_equal else ("fail" if two else "unknown"))
    level = _GRADE_LEVEL.get(x.grade)
    v.true(f"{w}: unknown grade {x.grade}", level is not None)
    level = 3 if level is None else level
    arm_raw: Dict[str, dict] = {}
    for a in x.arms:
        lst = raw[a.arm_id]
        for dr in a.deliveries:
            r = next(rr for rr, did in lst if did == dr.delivery_id)
            k = f"{w}.{dr.delivery_id}"
            v.eq(f"{k}: spend", dr.spend.exact, r["spend"])
            _check_metric(v, f"{k}: outcomes", dr.qualifying_outcomes, r["q_state"],
                          None if r["q"] is None else Fraction(r["q"]))
            if r["q_state"] == "confirmed":
                _check_metric(v, f"{k}: CPO", dr.cost_per_outcome, "confirmed" if r["q"] else "unavailable", r["cpo"])
            v.eq(f"{k}: numerator/denominator", (dr.numerator, dr.denominator), (r["n"], r["d"]))
            _check_metric(v, f"{k}: secondary rate", dr.secondary_rate, r["s_state"], r["rate"])
            v.eq(f"{k}: limit status on the exact rate", dr.meets_limit, _meets(r["rate"], req))
            single = frozenset([dr.delivery_id]) in cands
            if req.objective == "net_value" and not single:
                v.eq(f"{k}: net value without own candidate terms", (dr.primary.status, dr.primary.reason),
                     (MetricStatus.UNAVAILABLE, "no_candidate_value_terms"))
        is_cand = frozenset(a.delivery_ids) in cands
        combinable = is_cand and (len(a.delivery_ids) == 1 or p12.pooling == "verified")
        v.eq(f"{w}.{a.arm_id}: combined", a.combined, combinable)
        if not combinable:
            v.true(f"{w}.{a.arm_id}: uncombined arm reports a total", a.qualifying_outcomes.exact is None
                   and a.spend.exact is None and a.secondary_rate.exact is None and a.meets_limit is None)
            level = min(level, 3)
            continue
        states = {r["q_state"] for r, _ in lst}
        q_state = "pending" if "pending" in states else ("unavailable" if "unavailable" in states else "confirmed")
        q = sum(r["q"] for r, _ in lst) if q_state == "confirmed" else None
        spend = totals[a.arm_id]
        cpo = spend / q if q else None
        v.eq(f"{w}.{a.arm_id}: spend", a.spend.exact, spend)
        _check_metric(v, f"{w}.{a.arm_id}: outcomes", a.qualifying_outcomes, q_state,
                      None if q is None else Fraction(q))
        if q_state == "confirmed":
            _check_metric(v, f"{w}.{a.arm_id}: CPO", a.cost_per_outcome, "confirmed" if q else "unavailable", cpo)
        else:
            v.eq(f"{w}.{a.arm_id}: CPO withheld", a.cost_per_outcome.exact, None)
        s_states = {r["s_state"] for r, _ in lst}
        s_state = "pending" if "pending" in s_states else ("unavailable" if "unavailable" in s_states else "confirmed")
        rate = n = d = None
        if s_state == "confirmed":
            n, d = sum(r["n"] for r, _ in lst), sum(r["d"] for r, _ in lst)
            rate = Fraction(100 * n, d)
            v.eq(f"{w}.{a.arm_id}: secondary", (a.numerator, a.denominator), (n, d))
            v.eq(f"{w}.{a.arm_id}: meets_limit (unrounded)", a.meets_limit, _meets(rate, req))
        _check_metric(v, f"{w}.{a.arm_id}: secondary rate", a.secondary_rate, s_state, rate)
        # primary metric
        if req.objective == "cost_per_outcome":
            v.eq(f"{w}.{a.arm_id}: primary is CPO", a.primary.exact, cpo if q_state == "confirmed" else None)
        elif req.objective == "max_confirmed_outcomes":
            v.eq(f"{w}.{a.arm_id}: primary is outcomes", a.primary.exact, None if q is None else Fraction(q))
        net = None
        if req.objective == "net_value":
            per = _per_outcome(req, a.primary.inputs)
            net = per * q - spend if per is not None and q_state == "confirmed" else None
            v.eq(f"{w}.{a.arm_id}: net value", a.primary.exact, net)
        want_c = []
        if q is not None and q < 20:
            want_c.append(f"small_sample_outcomes:{q}<20")
        if a.denominator is not None and a.denominator < 30:
            want_c.append(f"small_sample_denominator:{a.denominator}<30")
        v.eq(f"{w}.{a.arm_id}: cautions", list(a.cautions), want_c)
        arm_raw[a.arm_id] = dict(q=q, q_state=q_state, spend=spend, cpo=cpo, rate=rate, n=n, d=d, net=net,
                                 meets=_meets(rate, req),
                                 q_due=next((r["q_due"] for r, _ in lst if r["q_due"]), None),
                                 s_due=next((r["s_due"] for r, _ in lst if r["s_due"]), None))

    # claim level (specification §4, written out here)
    if not two:
        level = 0
    elif not spend_equal:
        level = min(level, 3)
    v.eq(f"{w}: claim level", x.claim_level, _LEVEL_NAME[level])
    if x.grade == "reliable" and level == 5:
        v.eq(f"{w}: reliable comparison names one varied element", len(x.varied), 1)
    if x.grade == "confounded":
        v.true(f"{w}: confounded comparison names fewer than two varied elements", len(x.varied) >= 2)

    # differences, from raw arm figures
    leader = None
    if two and len(arm_raw) == 2:
        oth_id = next(a for a in arms_raw if a != ref_id)
        R, O = arm_raw[ref_id], arm_raw[oth_id]
        both_q = R["q_state"] == O["q_state"] == "confirmed"

        def diff(name, want):
            m = x.difference(name)
            v.eq(f"{w}: {name}", m.exact, want)
            if want is not None and m.unit != "count":
                v.eq(f"{w}: {name} rounding", m.reported, _r2(want))
            return m

        diff("qualifying_outcomes_difference", Fraction(O["q"] - R["q"]) if both_q else None)
        lift = x.difference("outcome_lift_pct")
        if not spend_equal:
            v.eq(f"{w}: lift suppressed on unequal spend", (lift.status, lift.exact),
                 (MetricStatus.NOT_APPLICABLE, None))
        else:
            diff("outcome_lift_pct", (Fraction(O["q"], R["q"]) - 1) * 100 if both_q and R["q"] else None)
        diff("cost_per_outcome_difference", O["cpo"] - R["cpo"] if R["cpo"] is not None and O["cpo"] is not None
             else None)
        diff("secondary_difference_pp", O["rate"] - R["rate"] if R["rate"] is not None and O["rate"] is not None
             else None)
        if req.objective == "net_value":
            diff("net_value_difference", O["net"] - R["net"] if R["net"] is not None and O["net"] is not None
                 else None)
        adv = x.difference("leading_arm_outcome_advantage_pct")
        if not spend_equal:
            v.eq(f"{w}: advantage suppressed on unequal spend", (adv.status, adv.exact),
                 (MetricStatus.NOT_APPLICABLE, None))
        elif both_q and R["q"] != O["q"]:
            leader, trailer = (ref_id, oth_id) if R["q"] > O["q"] else (oth_id, ref_id)
            lq, tq = arm_raw[leader]["q"], arm_raw[trailer]["q"]
            diff("leading_arm_outcome_advantage_pct", (Fraction(lq, tq) - 1) * 100 if tq else None)
        elif both_q:
            diff("leading_arm_outcome_advantage_pct", Fraction(0))
        v.eq(f"{w}: leading arm", x.leading_arm, leader)
        for dm in x.differences:
            v.true(f"{w}.{dm.name}: difference labelled projected", dm.basis.value == "historical_actual")
    else:
        v.eq(f"{w}: differences without two combined arms", (x.differences, x.leading_arm), ((), None))

    # finding text
    f = x.finding
    v.true(f"{w}: empty finding", bool(f.strip()))
    if level < 5:
        v.true(f"{w}: causal verb in a {x.grade} finding: {f}", not _CAUSAL.search(f))
        v.true(f"{w}: element credit in a {x.claim_level} finding", "isolates" not in f)
    for amount in re.findall(r"\$[\d.]+", f):
        v.true(f"{w}: money {amount} not written with two decimals", re.fullmatch(r"\$\d+\.\d\d", amount) is not None)
    for a in x.arms:
        if a.arm_id in arm_raw:
            r = arm_raw[a.arm_id]
            toks = _figure_tokens(r["spend"], r["q"], r["q_state"], r["cpo"], r["rate"], r["n"], r["d"], r["meets"],
                                  req, r["q_due"], r["s_due"])
            if req.objective == "net_value" and r["net"] is not None:
                toks.append(f"net value {_usd(r['net'])}")
        else:
            toks = [a.arm_id]
            for rr, did in raw[a.arm_id]:
                toks.append(did)
                toks += _figure_tokens(rr["spend"], rr["q"], rr["q_state"], rr["cpo"], rr["rate"], rr["n"], rr["d"],
                                       _meets(rr["rate"], req), req, rr["q_due"], rr["s_due"])
        for t in toks:
            v.true(f"{w}: finding omits {a.arm_id} figure {t!r}", t in f)
    for lst in raw.values():
        for rr, did in lst:
            for due in (rr["q_due"], rr["s_due"]):
                if due is not None:
                    v.true(f"{w}: pending date {due} not in finding", due.isoformat() in f)
                    if due > req.decision_deadline:
                        v.true(f"{w}: deadline note missing", "after the decision deadline" in f)
    if leader is not None and x.grade != "contaminated":
        adv = x.difference("leading_arm_outcome_advantage_pct")
        if adv.exact is not None:
            pos = f.find(f"had {_pct(adv.exact)}% more qualifying outcomes than")
            v.true(f"{w}: advantage sentence missing", pos >= 0)
            v.true(f"{w}: advantage names the wrong leader", pos >= 0 and leader in f[max(0, pos - 30):pos])
            if leader == ref_id:
                v.true(f"{w}: oriented lift not stated when the reference arm leads",
                       f"the observed lift is {_pct(x.difference('outcome_lift_pct').exact)}%" in f)
    wording = {"contaminated": "the difference cannot be credited", "confounded": "cannot be credited to any single",
               "treatment_unverified": "not verified", "incomplete": "cannot be concluded at the cutoff"}
    if x.grade in wording and two:
        v.true(f"{w}: {x.grade} wording missing", wording[x.grade] in f)

    # held fixed against the recorded text
    raw_lists = []
    for r in rows:
        m = _HELD_LIST.search(r.held_fixed)
        raw_lists.append(m.group(1) if m else "")
    for item in x.held_fixed:
        v.true(f"{w}: held-fixed item {item!r} not in the record", all(item.lower() in t.lower() for t in raw_lists if t))
    v.eq(f"{w}: held-fixed duplicates", len(set(x.held_fixed)), len(x.held_fixed))
    listed = [t for t in raw_lists if t]
    if listed and all(t == listed[0] for t in listed):
        chunks = [c for c in re.split(r",\s*(?:and\s+)?", listed[0]) if c.strip()]
        v.true(f"{w}: held-fixed items fewer than the recorded list", len(x.held_fixed) >= len(chunks))
        if "delivery dates" in listed[0]:
            v.true(f"{w}: recorded delivery dates dropped", "delivery dates" in x.held_fixed)

    # catalog facts and windows against the raw records
    defers = bool(_DEFERS.search(text))
    if x.grade == "treatment_unverified" or defers:
        v.true(f"{w}: catalog facts missing", bool(x.catalog))
    for c in x.catalog:
        did = next((d for d in arms_raw.get(c.arm_id, ()) if ds.deliveries[d].ad_id == c.ad_id), None)
        v.true(f"{w}: catalog ad {c.ad_id} is not {c.arm_id}'s ad", did is not None)
        ad = ds.ads.get(c.ad_id)
        v.true(f"{w}: catalog ad {c.ad_id} not found", ad is not None)
        if ad is not None:
            v.eq(f"{w}.{c.ad_id}: catalog fields", (c.cta, c.ad_copy, c.media_path), (ad.cta, ad.ad_copy, ad.media_path))
        segs = [s for s in ds.segments_by_delivery.get(did, []) if s.reported_on <= req.as_of] if did else []
        v.eq(f"{w}.{c.ad_id}: segments (cutoff applied)", set(c.segment_ids), {s.segment_report_id for s in segs})
        v.eq(f"{w}.{c.ad_id}: played window", c.played_window_ms,
             (min(s.segment_start_ms for s in segs), max(s.segment_end_ms for s in segs)) if segs else None)
    if defers and two:
        per = {}
        for a, ids in arms_raw.items():
            ads = {ds.deliveries[d].ad_id for d in ids}
            per[a] = ds.ads[ads.pop()] if len(ads) == 1 else None
        if all(per.values()):
            oth_id = next(a for a in arms_raw if a != ref_id)
            ra, oa = per[ref_id], per[oth_id]
            vtext = " | ".join(x.varied)
            found_diff = False
            if (ra.cta or "") != (oa.cta or ""):
                found_diff = True
                v.true(f"{w}: catalog CTA difference not in varied",
                       f"{ra.cta or 'none'} versus {oa.cta or 'none'}" in vtext)
            rb, ob = ra.media_path.rsplit("/", 1)[-1], oa.media_path.rsplit("/", 1)[-1]
            if rb != ob:
                found_diff = True
                v.true(f"{w}: catalog media difference not in varied", f"{rb} versus {ob}" in vtext)
            wins = {}
            for a in (ref_id, oth_id):
                segs = [s for d in arms_raw[a] for s in ds.segments_by_delivery.get(d, []) if s.reported_on <= req.as_of]
                wins[a] = (min(s.segment_start_ms for s in segs), max(s.segment_end_ms for s in segs)) if segs else None
            if wins[ref_id] and wins[oth_id] and wins[ref_id] != wins[oth_id]:
                found_diff = True
                for ms in wins[ref_id] + wins[oth_id]:
                    v.true(f"{w}: window bound {ms} ms not in varied",
                           f"{format((Fraction(ms, 1000)).__round__(3).__float__(), 'g')} s" in vtext)
            if found_diff:
                v.true(f"{w}: generic presentation kept despite catalog differences",
                       "presentation (not verified)" not in x.varied)

    # evidence
    pairs = {(r.comparison_id, r.delivery_id) for r in rows}
    for r in x.evidence:
        if r.table == "ab_tests":
            v.true(f"{w}: ab_tests ref {r.source_id}/{r.delivery_id} not recorded", (r.source_id, r.delivery_id)
                   in pairs)
            continue
        attr = _TABLE_ATTR.get(r.table)
        v.true(f"{w}: unknown table {r.table}", attr is not None)
        rec = getattr(ds, attr).get(r.source_id) if attr else None
        v.true(f"{w}: ref {r.source_id} not found in {r.table}", rec is not None)
        if rec is not None and hasattr(rec, "reported_on") and r.role in ("used", "used_pending", "played_window"):
            v.true(f"{w}: ref {r.source_id} reported after cutoff", rec.reported_on <= req.as_of)
    cited = {(r.table, r.source_id) for r in x.evidence}
    for a, lst in raw.items():
        for rr, did in lst:
            v.true(f"{w}: delivery {did} not cited", ("delivery_report", did) in cited)
            for rec, table in ((rr["o"], "outcome_reports"), (rr["s"], "secondary_reports")):
                if rec is not None:
                    v.true(f"{w}: {rec.report_id} not cited", (table, rec.report_id) in cited)
    for c in x.catalog:
        v.true(f"{w}: catalog ad {c.ad_id} not cited", ("ads", c.ad_id) in cited)
        for sid in c.segment_ids:
            v.true(f"{w}: segment {sid} not cited", ("video_segment_metrics", sid) in cited)

    # contract view: JSON-native, digits intact
    from .comparisons import contract_entry
    e = contract_entry(x)
    back = json.loads(json.dumps(e), parse_float=Decimal)
    v.eq(f"{w}: contract causal_status", back["causal_status"], {"grade": x.grade, "reasons": list(x.grade_reasons)})
    for ea, a in zip(back["arm_results"], x.arms):
        v.eq(f"{w}.{a.arm_id}: contract spend digits", ea["spend_usd"], a.spend.reported)
        v.eq(f"{w}.{a.arm_id}: contract rate digits", ea["secondary"]["value"], a.secondary_rate.reported)
        v.eq(f"{w}.{a.arm_id}: contract limit status is settled only", ea["secondary"]["meets_limit"],
             arm_raw[a.arm_id]["meets"] if a.arm_id in arm_raw else None)
        v.eq(f"{w}.{a.arm_id}: contract deliveries", [d["delivery_id"] for d in ea["deliveries"]],
             [] if a.combined else [d.delivery_id for d in a.deliveries])


def validate_case_comparisons(ds: Dataset, cc: CaseConstraints, cases: CaseComparisons) -> ComparisonValidationReport:
    v = _V()
    visible, hidden = _visible_comparisons(ds, cases.case_id)
    v.eq("visible comparisons", sorted(x.comparison_id for x in cases.analyses), sorted(visible))
    v.eq("hidden comparisons", cases.hidden_after_cutoff, hidden)
    p12 = {a.comparison_id: a for a in cc.experiments}
    cands = _raw_candidates(ds, cases.case_id)
    for x in cases.analyses:
        if x.comparison_id in visible and x.comparison_id in p12:
            _check_one(v, ds, x, visible[x.comparison_id], p12[x.comparison_id], cands)
    return ComparisonValidationReport(cases.case_id, not v.errors, tuple(v.errors), v.checks)
