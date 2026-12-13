# P2-A: Decision Metric Specification

Labels: **[C]** confirmed by data or sample reproduction; **[S]** strongly supported; **[U]** unresolved.

**Confirmed decisions (P2.0, approved by the user 2026-12-13).** These replace the earlier recommendations.
- **D1:** ROUND_HALF_EVEN for reported metrics; ROUND_HALF_UP for financial calculations at defined boundaries; unrounded values for threshold checks (§1.3).
- **D2:** the four false creative holds (case_50, 88, 433, 459) are corrected in P1.2 (limit family `test_slot_terms`), with regression tests.
- **D3:** a creative hold is released only when every explicit requirement clause has verified supporting evidence (`p2_architecture.md` §5).
- **D4:** creative evidence comes from a reviewed, structured inspection file. No paid vision API.
- **D5:** historical actual metrics are preserved; projected booking metrics are added separately and labelled (§2.2).
- **D6:** net value (*k* − *i*) · *q* − *c* only when the terms are supported, effective at the decision cutoff, and not double-counted (§2).

**Global rules.**
- **Single evidence interpretation.** Every metric reads P0 `CaseEvidence` and P1.1 `Candidate` aggregates, and every pass/fail reads P1.2 results. There is no second parser of report tables.
- **Visibility.** `reported_on ≤ as_of`, the latest snapshot supersedes earlier ones, a NULL count means pending, and pending results are never filled from older settled snapshots (P0 R2–R3) [C].
- **Arithmetic.** Exact `Fraction` and `Decimal` until display; display rounding at 2 dp, half-even (D1, confirmed, §1.3).
- **Missing values.** `null` means the value can't be reported, and `0` means a measured zero (contract) [C].

---

## 1. Field-level conventions

### 1.1 Status vocabulary (contract) [C]

| Status | Meaning | When it is produced |
|---|---|---|
| `confirmed` | Settled by the cutoff | P1.1 `ValueState.MEASURED` or `MEASURED_ZERO` |
| `pending` | Still expected | `PENDING` (a NULL count with `settles_on`) |
| `unavailable` | No usable value at the cutoff | `UNAVAILABLE`, a zero denominator, or a CPO with zero outcomes |
| `partial_window` | Covers part of the measurement window | Only reference or peer reports whose definition says "The final day is a partial export" (19 outcome reports). Never a candidate [C] |
| `projected` | Forecast | Booking-option projections (blocks or alternatives) and worst-case bounds |

### 1.2 Units [C]
- `USD` for cost_per_outcome and net_value.
- `count` for max_confirmed_outcomes.
- `percent` for secondaries.

### 1.3 Rounding [C evidence; D1 confirmed]
- **Reported metrics** (`value` fields in `decision_metrics`, rates, ratios shown in rationale): ROUND_HALF_EVEN to 2 dp. This matched 10/10 distinguishing ties in the samples (discovery §2.2).
- **Financial calculations at defined boundaries** (money amounts where a calculation is settled, such as the P1.3 objective value `round_half_up(value, 2)` and dollar figures derived from it): ROUND_HALF_UP, as already implemented in P1.1 `numeric.round_half_up`. Rounding happens only at the boundary, never in intermediate arithmetic.
- **Threshold checks** (`meets_limit`, floors, caps, deadlines, budget fit): decided on the exact unrounded `Fraction` or `Decimal` value, never on a displayed value. 206/206 samples agree.

---

## 2. Primary metric, per objective

Inputs:
- *q* = qualifying outcomes and *c* = spend, both from P1.1 `Candidate.outcome.count` and `Candidate.spend_usd`.
- These come from `outcome_reports` (`stage='outcome'`, `event = success_event`, qualified by the P0 R1 definition) and `delivery_report.spend_usd`.
- Aggregation level: (ad, scope) candidate, summing comparable deliveries only (Q1).

| Objective | name / unit | Formula | Sample check |
|---|---|---|---|
| cost_per_outcome | `cost_per_outcome` / USD | *c* ÷ *q* | 244 entries; all match except 9 half-cent ties [C] |
| max_confirmed_outcomes | `max_confirmed_outcomes` / count | *q* | 10/10 [C] |
| net_value, request value *v* | `net_value` / USD | *v·q − c* (historical total; incentive not used because no request has both, 0/537) | 16/16 [C] |
| net_value, contribution terms (question or limit text) | `net_value` / USD | (*k* − *i*) · *q* − *c*, where *k* is the contribution per outcome in force at the cutoff (P1.2 `ValueTerm`) and *i* is the request incentive | [S] (D6 confirmed). Same algebra as the question's alternatives formula (case_59: "subtract the per-order incentive … then subtract the reservation price"). Applied only when all three D6 conditions hold (below) |

**D6 conditions (confirmed).** The contribution formula is used only when:
1. **Supported:** *k* (and *i*, when subtracted) come from explicit terms in the question or a visible limit row, cited by `source_id`. No term is inferred.
2. **Effective at the decision cutoff:** the term's effective date is ≤ `as_of`; a term that starts later (for example "next window") is not used.
3. **Not double-counted:** the incentive is subtracted once; it is not subtracted when *k* is already stated net of it, and a request value *v* and a contribution *k* are never combined for the same outcomes.

If any condition fails, `net_value` falls back to the request-value row above when that applies, or is reported as `null` with the reason. It is never estimated.

### 2.1 Missing, zero and pending handling

| Outcome state | cost_per_outcome | max_confirmed_outcomes | net_value | Confidence |
|---|---|---|---|---|
| MEASURED (*q* > 0) | value, confirmed | *q*, confirmed | value, confirmed | [C] |
| MEASURED_ZERO | `null`, **unavailable** (denominator zero) | `0`, confirmed | −*c*, confirmed | contract [C]; per-objective split [S] |
| PENDING | `null`, pending (detail: settles_on, before or after the deadline) | `null`, pending | `null`, pending | [C] |
| UNAVAILABLE | `null`, unavailable | `null`, unavailable | `null`, unavailable | [C] |

case_55 ad_46 shows the MEASURED_ZERO case:
- outcome-report_1661 is the final 0, which supersedes outcome-report_1660;
- `qualifying_outcomes: 0`, CPO `null` / unavailable;
- the secondary stays measured: 40/725 = 5.52%, meeting the ≤ 8% limit (P1.2 investigation).

P1.1 counts over all 537 cases: 1336 measured, 10 zero, 31 pending (all 31 settle after the deadline).

### 2.2 Booking options (blocks and alternatives) [S, D5 confirmed]
- Keep the historical actual primary unchanged (the sample convention). A projection never overwrites or replaces it.
- Projections are separate, explicitly labelled fields with `status: "projected"` and a stated basis. Rationale text names them as projected.
- Add `projection: {outcomes: floor(price·q/c), net_value?, status: "projected", basis: "price × historical outcomes ÷ historical spend, rounded down"}`.
- Examples: case_54 ad_41 projects 11 outcomes at $150; case_59 ad_101 projects 21 outcomes with net $46.65 (P1.3 values) [C].

---

## 3. Secondary metric

- **Inputs.** `secondary_reports` (`metric = request.secondary_metric`), giving *n* (numerator) and *d* (denominator), plus `window_days`. Taken from P1.1 `SecondaryAggregate`, which sums comparable deliveries.
- **Formula.** rate = 100·*n*/*d* in percent, exact `Fraction` [C, 205/206 samples; the one difference is a half-even tie].
- **Pass/fail.**
  - `<=` passes if rate ≤ limit; `>=` passes if rate ≥ limit. Both are inclusive and exact.
  - The result is taken from P1.2 `secondary_threshold` so that there is one decision [C: 206/206].
- **Denominators** are not outcome counts.
  - Only 1/1387 secondary denominators equals the outcome count; 886 equal a funnel-event count (P1.2 investigation) [C].
  - Always report *n* and *d* and never re-derive them.

**States.**

| State | Fields |
|---|---|
| measured | value, `confirmed`, `meets_limit` true or false |
| measured zero | `0`, `confirmed`, true for `<=` (1 sample) |
| pending | `null`, `pending`, `meets_limit: null`; the evidence detail gives "Expected <settles_on>" (64 samples) |
| unavailable (no report, or *d* = 0) | `null`, `unavailable`, `null` |
| worst-case bounded (case_642, 643) | value `null`, `pending`, plus `bound: {best_pct, worst_pct, status: "projected"}` and `meets_limit` from P1.2's worst-case result (true for case_642 ad_191: worst 2% ≤ 2%) [S] |

**Window.**
- Seven-day metrics always have `window_days` = 7 (145/145) [C].
- Other windows (2–8 days) come from the record. They are quoted in the evidence detail ("1 of 25 over 7 days"), not used for status.

**Second safety metric** (case_382, case_429): report as an additional object `other_secondary` with the same fields and with `meets_limit` from P1.2's `second_metric_gate` [S]. The contract has one `secondary` slot, so the extra object is additive.

---

## 4. Spend and budget figures

| Metric | Formula and source | Level | Notes |
|---|---|---|---|
| `spend_usd` (historical) | Σ `delivery_report.spend_usd` over the candidate's comparable visible deliveries | candidate | Decimal from the float repr [C, 266/266 samples] |
| Allocation | P1.3 `Allocation.amount_usd` | candidate | Integer in all samples |
| Unallocated | budget − Σ allocations (P1.3) | case | Test cost is never subtracted (problem statement) [C] |
| Budget utilization | Σ allocations ÷ budget | case | Not in the contract. Rationale only, when asked [S] |
| Test cost | arms × per-arm media + one-time fees | proposed comparison | Comparison specification §6 |

---

## 5. Diagnostic (non-objective) metrics

Clicks, impressions, CTR, interactions, video starts and funnel events are never the objective (statement: "How many people clicked it is a metric") [C]. They appear only in:
- contrast evidence, e.g. the click-decoy template "$S spent, N impressions, K clicks" (17 sample refs);
- question asks.

| Metric | Formula | Source |
|---|---|---|
| CTR | clicks ÷ impressions | `delivery_report` |
| Funnel count | `outcome_reports` where `stage='funnel'`, by `event` | P0 funnel snapshots |
| Segment retention | playbacks_at_end ÷ playbacks_at_start | `video_segment_metrics` |
| CTA clicks per 100 playbacks | 100 · cta_clicks ÷ playbacks_at_start for the segment | `video_segment_metrics`. case_34: 29/549 → 5.28 per 100 [C, matches the rationale] |

Segments are visible only when `reported_on ≤ as_of`, and timestamps are measured from the start of the original video (statement) [C].

---

## 6. Question-specific computed answers (rationale or finding)

These come from samples and question templates. Each is a deterministic calculator triggered by an explicit parsed template, never by guessing.

| Ask | Formula | Example | Confidence |
|---|---|---|---|
| Outcomes per $100 | 100·*q*/*c* | case_05: 41.51 vs 28.57 claims per $100 | [C] |
| Combined CPO across deliveries or markets | Σ*c* / Σ*q* over the named deliveries | case_06: $105 / 37 = $2.84 | [C] |
| Largest tolerable secondary numerator | floor(limit · *d* / 100) | case_03 ("four late orders out of 23 … failed 6%"): floor(0.06·23) = 1 | [S] |
| Combined secondary across funded markets | Σ*n* / Σ*d* | case_07: "two failures in 28 reviews combined" | [C] |
| Pending variant counterfactual | CPO of the pending ad if it cleared, with the same formula on its confirmed count | case_04: ad_15 $5.85 vs ad_16 $3.94 | [C] |
| Test shortfall or room | available − estimated cost | case_636: 60 − 50 = 10 spare; case_637: 30 − 50 = −20 shortfall | [C] |
| Projected outcomes for a booking | floor(price · *q*/*c*) | case_54: 11 vs 7 | [C] (P1.3) |
| Worst-case rate | (*k* + *u*)/*N* | case_642: 2/100 = 2% | [C] (P1.2) |
| Observed lift (equal-spend arms) | *q*_B/*q*_A − 1 | case_32: 18/12 − 1 = 50% | [C] |

Unresolved [U]: a complete inventory of ask templates in the 500 scored questions. Approximate regex counts: 81 timestamp or window asks, 45 timing, 37 projection, 13 tolerance or worst case. An approximate regex is not an inventory, so P2.3 starts by building the template table, as was done for rules.py.

---

## 7. Evidence references required per metric

| Metric | Required `source_id`s | Detail template (sample-derived) |
|---|---|---|
| Primary | the outcome report(s) used (P1.1 provenance role `outcome`); superseded reports optional | "<region> qualifying outcome report for ad_N" |
| Secondary | the secondary report(s) used | "<Metric> was n of d over w days." or "<Metric> is pending. Expected <Mon D>." |
| Spend | the delivery IDs of funded and contrast candidates | "ad_N ran in <region> on <Mon D> and spent $S." |
| Caps | the scope ID ("Eligible placement in X. Spend cap $N.") and the ad-limit ID (limit reason) | |
| Objective, budget, cutoff | case ID | "<Objective phrase>. The budget is $B and the evidence cutoff is <Mon D>." |

---

## 8. Edge cases and evaluator traps

1. **Superseded outcome reports.** For example case_55 and the R1 qualification rules: cite the governing report, never a superseded cumulative count [C].
2. **Pending primary or secondary settling after the deadline.** All 31 pending outcomes and 15 of 76 pending secondaries settle after the deadline. The rationale must say that the result cannot change today's booking (case_01 sample wording) [C].
3. **Ineligible-scope twin with better numbers.** case_02: Chicago's 30 requests came from an ineligible audience. Never list it as a metric entry. Cite it only as contrast [C].
4. **Peer and reference extracts** use different events or partial windows. Report them as benchmark notes with `partial_window` where the definition says so, never as decision metrics [C].
5. **Pooled same-arm deliveries** (10 candidates): report combined *q*, *c*, *n* and *d*, and list both delivery IDs [C].
6. **Zero denominator secondary** gives `unavailable`, never 0% [C].
7. **A `>=` floor metric** (case_76, 382) reads "at least" in the text, and `meets_limit` uses ≥ [C].
