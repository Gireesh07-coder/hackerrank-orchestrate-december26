# P2 Discovery Report: Decision Metrics, Comparisons, Creative Recommendations

Discovery and architecture only. No implementation code, no `output.csv`, and no changes to P0–P1.3.

Confidence labels:
- **[C] confirmed:** reproduced from the data or the samples by a probe.
- **[S] strongly supported:** consistent with all available evidence but not directly testable.
- **[U] unresolved:** needs a decision or more evidence.

Companion documents:
- `p2_metric_specification.md` (P2-A)
- `p2_comparison_specification.md` (P2-B)
- `p2_creative_analysis.md` (P2-C)
- `p2_architecture.md` (P2-F and the roadmap)

---

## 0. Baseline [C]

| Item | Value |
|---|---|
| Branch | `claude/gracious-volta-wxwujm` |
| HEAD = origin | `a7902c7660ddd2b974e85c7a8e7ce4dfd2e9b360` (P1.3) |
| Working tree before this phase | clean; `log.txt` is git-excluded |
| Tests | 197 passing (P0 55, P1.1 45, P1.2 60, P1.3 37) |
| Digests | candidates `8a6416b6…`; constraints `0ebbe1a3…`; optimizer `32d392e3…` |

Inputs read:
- `problem_statement.md` and `dataset/output_json.md` (the output contract);
- `sample_output.csv` (37 rows) and both request CSVs;
- all 8 SQLite tables, 30 briefs and 88 media files;
- `code/campaign_agent/**`, `case_intelligence.md`, `business_rule_investigation.md` and `p1_allocation_architecture.md`.

The probe scripts lived in the session scratchpad. No repository code was added.

---

## 1. What the remaining output fields need

`allocations_json` and `unallocated_budget_usd` are produced by P1.3 and match **37/37** samples exactly [C]. P2 must produce the other five columns.

| Column | Sample presence | What it must contain (from 37 samples plus the contract) |
|---|---|---|
| `decision_metrics_json` | 37/37 non-empty; 270 entries | **One entry per P1.1 candidate.** The sample set of (ad, scope) pairs equals P1.1's candidate set in **37/37** cases [C], including unfunded, failing and pending candidates. |
| `evidence_refs_json` | 37/37; 8–27 refs (752 total) | Case ref, scope refs, every outcome and secondary report behind the metrics, the deliveries funded or explicitly contrasted, active ad limits of funded pairs, and the creative, segment or comparison sources that are used. |
| `comparisons_json` | 7/37 non-empty | One `analyzed` entry for every completed comparison visible in the case (2/2 sample cases that have one). A `proposed` entry when the question asks for a test (6 samples). |
| `creative_recommendations_json` | 7/37 non-empty | Only when the question asks for a creative edit, test, idea or brief. Every one cites a timestamp, an image detail or a line of copy. |
| `rationale` | 37/37; 22–43 words (median 30) | Plain-language decision. It names the funded ad and the metric, explains why the alternative loses, and answers the question's computed ask (for example "41.51 claims per $100", "4 late orders out of 23", "two arms cost $20 more than the balance"). |

---

## 2. Sample-output reverse engineering (P2-D)

### 2.1 `decision_metrics_json` [C unless marked]

**Entry set.** Exactly the P1.1 candidates: 37/37 cases. Ineligible-scope pairs, peers and reference extracts are never listed.

**Entry keys.**
- 266/270 entries have `ad_variant_id`, `scope.scope_id`, `primary`, `secondary`, `qualifying_outcomes` and `spend_usd`.
- The 4 exceptions are all case_01, the hand-written contract example. They lack `qualifying_outcomes` and `spend_usd`, and their `secondary` adds `numerator` and `denominator`.
- **Recommendation [S]:** always emit `qualifying_outcomes`, `spend_usd`, `secondary.numerator` and `secondary.denominator`. The contract asks for "the counts behind a rate when needed to check the result", so extra keys cost nothing and satisfy both styles.

**Primary metric.**

| Objective | Name | Unit | Value | Type | Entries |
|---|---|---|---|---|---|
| `cost_per_outcome` | `cost_per_outcome` | USD | spend ÷ outcomes | float | 244 |
| `max_confirmed_outcomes` | `max_confirmed_outcomes` | count | outcomes | int | 10 |
| `net_value` (request value) | `net_value` | USD | value × outcomes − spend (historical total) | float | 16 |

All 270 sample primaries are `confirmed`. No sample shows a pending, zero or unavailable primary; those conventions come from the contract only (see the metric specification).

**Secondary metric.**
- Name, operator and limit are copied from the request: 270/270.
- Value = numerator ÷ denominator × 100, in percent.
- Status: 205 confirmed (including 1 measured zero shown as `0.0` with `meets_limit: true`), 64 pending (`value: null`, `meets_limit: null`).
- `meets_limit` is computed on the **exact unrounded** rate. It agrees with the sample in 206/206 settled entries, and rounding never flips it in the samples.

**Values reproduced.** Recomputed from P1.1 candidates:
- primary: 261/270 exact;
- secondary: 205/206 exact.

All 10 differences are exact half-cent ties (§2.2).

### 2.2 Rounding: conflicts with approved decision Q4 [C evidence, U decision]

Every exact half-cent value in the samples is rounded **half to even**, never half-up.

| Exact value | Sample shows | Half-up would give |
|---|---|---|
| 5.125 (case_02, two pairs) | 5.12 | 5.13 |
| 9.125 (case_07) | 9.12 | 9.13 |
| 4.625 (case_11) | 4.62 | 4.63 |
| 8.125 (case_13) | 8.12 | 8.13 |
| 3.625 (case_16, case_30) | 3.62 | 3.63 |
| 7.625 (case_29) | 7.62 | 7.63 |
| 6.625 (case_30) | 6.62 | 6.63 |
| 3.125 % secondary (case_22) | 3.12 | 3.13 |
| 9.875 (case_02) | 9.88 | 9.88 (both rules agree) |

- Totals: 10/10 distinguishing ties are half-even; 0/10 are half-up.
- This also matches Python's `round()` on floats, because these values are exact in binary.
- **Decision needed (D1).** Q4 (ROUND_HALF_UP) was approved for financial rounding. Allocations are whole dollars and never hit a tie, so P1.3 is unaffected. For **reported metric values**, I recommend ROUND_HALF_EVEN to 2 dp, because it matches 10/10 samples. ROUND_HALF_UP would make about 10 of 270 sample metric values (3.7%) differ.

### 2.3 Number formatting [C]
- `allocation_usd`: JSON integers in 59/59.
- `unallocated_budget_usd`: integer text ("15", "0"), 37/37.
- Metric values are JSON numbers. 49 integral primaries appear as floats (`6.0`); max-outcome counts appear as ints.
- **Recommendation [S]:** emit Decimal with trailing zeros trimmed (`6`, `2.84`). JSON number equality makes `6` and `6.0` equal; the risk is only a string comparison by the evaluator. [U] We cannot tell which comparison it uses.

### 2.4 `evidence_refs_json` [C]

| Source prefix | Count in samples | Rule found |
|---|---|---|
| `secondary-report_*` | 270 | Every secondary report used by any candidate's metric (37/37 cases, exact set). Detail: "Seven-day uninstall rate was 1 of 25 over 7 days." or "… is pending. Expected Jun 8." |
| `outcome-report_*` | 269 | Every outcome report used (36/37 exact; case_01 omits one). Detail: "<region> qualifying outcome report for ad_N". |
| `delivery_*` | 78 | Funded deliveries plus **contrast** deliveries, i.e. the ad that a naive reading would pick (most clicks, cheaper but failing, ineligible source). 18/37 cite exactly the funded deliveries; 19 add contrasts. Two templates: "ran in X on D and spent $S" and "…$S spent, N impressions, K clicks" for the click-decoy. |
| `scope_*` | 67 | Funded scopes (26/37) or all candidate scopes (10/37). "Eligible placement in X. Spend cap $N." |
| `case_*` | 37 | Always exactly one, the case itself: objective, budget and cutoff ("Lower cost per … The budget is $N and the evidence cutoff is Mon D."). |
| `ad-limit_*` | 10 | Active limits of funded pairs (35/37 exact); case_17 and case_35 also cite limits that block competing ads. |
| `ad_*` | 15 | Creative or copy claims. |
| `video-segment_*` | 4 | Timestamp claims. |
| `ab-test_*` | 2 | Analyzed comparisons. |

### 2.5 `comparisons_json` [C]
- **Analyzed** (case_01 ab-test_01 reliable; case_32 ab-test_32 confounded):
  - keys `status`, `comparison_id`, `arms` (arm IDs), `varied`, `held_fixed`, `finding`;
  - the finding states each arm's primary and secondary, which arm met the limit, and (case_32) the spend per arm, outcomes and lift, plus the caveat "Both the flavor and cup count changed".
- **Proposed:** `comparison_id: null`, descriptive arm names, `varied`, `held_fixed` and a `decision_rule` that names the primary-metric direction **and** the secondary limit. With test prices (case_636/637), also:
  - `estimated_cost_usd` = 2 × $25 = 50;
  - `available_for_test_usd` = the rollout's `unallocated_budget_usd` (60 and 30);
  - `fits_budget` = (50 ≤ 60) true, and (50 ≤ 30) false.

### 2.6 `creative_recommendations_json` [C]
- There are 7 entries. Keys are always `ad_variant_id`, `element` and `proposed_change`. Five entries add `reference`, and four add `reason` and `source_id`.
- References are a timestamp (case_01 "00:03–00:04", video-segment_02; case_34 "00:04–00:07.8", video-segment_473), an image detail (case_32 "The winning still shows one Da Hong Pao oolong cup.") or an exact copy line (case_636/637).
- **Verified by inspection:** frames I extracted from `media/starbucks/scheduled-pickup-1094349916323568.mp4` show "Order ahead in the app" with a phone at about 3.5 s and the pickup-time selector from about 5 to 7 s. These are consistent with the sample timestamps (`p2_creative_analysis.md` §3).

### 2.7 `rationale` [C]
- Length is 22–43 words. It names the funded ad or market, the primary value, and the secondary check.
- It answers the question's computed ask, for example:
  - case_05 "41.51 eligible claims per $100 … compared with 28.57";
  - case_03 "four late orders out of 23 … failed the 6% limit";
  - case_06 "spent $105 … 37 times, or $2.84 per confirmed download";
  - case_34 "29 CTA clicks across 549 starts (5.28 per 100), versus 0.71";
  - case_637 "two arms cost $20 more than the balance".
- These numbers appear **only** in `rationale` (and sometimes `finding`), so they need a computed "question answer" step (metric specification §6).

---

## 3. Coverage the scored set requires

Archetype counts come from `case_intelligence.md` (verified there). The other figures were computed in this phase.

| Need | Scored cases | Evidence |
|---|---|---|
| `decision_metrics_json` entries | 500 cases, 1107 candidates | P1.1 |
| Completed comparison to analyze | 98 | `experiments.py` grades: 35 reliable (34 scored), 27 confounded, 20 treatment-unverified, 12 incomplete, 4 contaminated |
| Test design or feasibility (A7) | 64 | case_intelligence A7 |
| Benchmark-validity statement (A8) | 58 | 40 own-ineligible plus 17 peer reference extracts, plus case_275 |
| Conditional follow-up test (A10) | 20 (10 condition met) | P1.2 `followup_condition` |
| Creative gate (A6) | 66 cases, 128 candidates with a creative hold | P1.2 and `p2_creative_analysis.md` |
| Timestamp or window asks | 81 (approximate regex over directive sentences) | probe |
| "What did the comparison establish / credit" | 32 (approximate) | probe |
| Projection or forecast wording | 37 (approximate) | probe |

---

## 4. Evaluator-oriented risk analysis (P2-E)

The statement scores three axes: **Evidence** (right brief and records, correct scope, cutoff), **Reasoning** (metrics from the right records, creative claims follow from the evidence, test design answers the question with cost and timing) and **Decision** (objective, eligibility, budget, secondary limit).

| # | Risk | Severity | Frequency | Mitigation |
|---|---|---|---|---|
| R1 | 128 candidates in 66 scored cases stay HELD for creative inspection, so the rollout is unfunded where the intended answer funds the compliant ad | Critical | 66 cases (13%) | Creative inspection (P2-C); see the policy decision D3 |
| R2 | P1.2 misclassifies 4 test-slot quotes as creative requirements (case_50, 88, 433, 459) | High | 4 | P1.2 rule fix (D2); needs approval |
| R3 | Causal claims from non-reliable comparisons ("the new opening caused the lift") | Critical per case | 63 of 98 comparisons non-reliable | Wording is generated from `causal_status` only (comparison specification §4) |
| R4 | Missing analyzed entry for a visible completed comparison | High | 98 | One entry per assessment, always |
| R5 | Wrong rounding at half-cents (D1) | Medium | about 4% of values | Half-even for metrics |
| R6 | Wrong primary for pending, zero or unavailable outcomes (dividing by zero, or showing 0 as confirmed CPO) | High | 41 candidates | Metric specification §2 |
| R7 | Citing ineligible-scope or peer records as evidence for funding | High | 57 cases with references | References are emitted only as benchmark notes |
| R8 | Question's computed ask not answered (per $100, tolerance, shortfall, combined CPO, clicks per 100 playbacks, projected outcomes) | High | at least 100 cases | Question-answer calculators (metric specification §6) |
| R9 | Test-cost and timing errors: subtracting the test cost from `unallocated`, missing `fits_deadline` | Medium | 64 | Comparison specification §6 |
| R10 | Generic creative recommendations without timestamp, image or copy evidence | Medium | 100+ | A recommendation requires a citable reference, or it is not emitted |
| R11 | Claiming visual content that was not inspected | Critical per case | all creative claims | The inspection record is mandatory for any visual claim |
| R12 | Proposing a follow-up when the A10 condition is not met | Medium | 10 | P1.2 `followup_condition_not_met` gates it |
| R13 | Statistical overreach (p-values, CIs without variance data) | Medium | any | None emitted by default (comparison specification §5) |
| R14 | Correct allocation but a rationale that does not explain the decoy (most clicks, cheaper but failing) | Medium | most cases | Contrast-candidate selection (architecture, evidence module) |
| R15 | Fixed-option bundles (case_293, 442) still held | Medium | 2 | P3 |

---

## 5. Decisions needed before implementation

| ID | Question | Recommendation |
|---|---|---|
| D1 | Rounding for **reported metrics**: half-even (matches 10/10 sample ties) or half-up (approved Q4)? | Half-even for metric display. Keep half-up for any financial boundary (none occurs today). |
| D2 | Fix P1.2 `LIMIT_FAMILIES` so test-slot quotes ("Signed placement clearance … test slot", "Both slots attach … Standard costs …") are not creative requirements? Affects 4 candidates. | Yes, as a separate, approved P1.2 patch with regression tests. |
| D3 | Policy for releasing creative holds: may a recorded, evidence-cited inspection (segment window plus extracted frames, or the image, plus copy and CTA) release a hold? Who or what performs the visual judgement at run time? | Release only with a complete inspection record that satisfies every clause. Otherwise keep the hold. See `p2_creative_analysis.md` §5. |
| D4 | Model use for visual inspection: is a vision-capable model call allowed at run time (it needs a key and adds cost that `usage_report.md` must record), or should inspection be limited to deterministic evidence plus a reviewed inspection ledger? | Pluggable inspector with a cache; the default is deterministic only, which keeps holds. |
| D5 | For booking options (blocks and alternatives), report the historical confirmed metric (sample convention) and add a `projected` figure, or replace the primary with the projection? | Keep historical confirmed and add a `projection` sub-object with `status: projected`. |
| D6 | For net_value cases priced by contribution terms (question or limit text), is primary.value equal to (contribution − incentive) × outcomes − spend? | Yes [S] (this is the question's own formula for alternatives); label it in the evidence ref. |

---

## 6. Recommended P2 order (details and acceptance criteria in `p2_architecture.md` §8)

1. **P2.0** Approved patches: D1 rounding policy constant and the D2 P1.2 rule fix.
2. **P2.1** Decision metrics plus evidence references. These cover all 500 cases and are fully deterministic.
3. **P2.2** Analyzed comparisons (98) with causal-status-gated wording.
4. **P2.3** Question-answer calculators and rationale templates.
5. **P2.4** Proposed tests and feasibility (A7, A10, and question asks).
6. **P2.5** Creative inspection records and recommendations (depends on D3 and D4).
7. **P2.6** Output schema validator and evaluator checks.
