# P2-B: Experiment and Comparison Specification

Labels: **[C]** confirmed; **[S]** strongly supported; **[U]** unresolved.

**Source.**
- `ab_tests.sqlite` (columns `comparison_id`, `arm_id`, `delivery_id`, `assignment_method`, `changed_element`, `held_fixed`, `reported_on`), joined through P0 `ComparisonEvidence`.
- The reliability grade comes from P1.2 `experiments.py` (`ComparisonAssessment`).

---

## 1. Inventory [C]

| Fact | Value |
|---|---|
| Visible comparisons | 98, at most 1 per case (439 cases have none) |
| Arms per comparison | always 2 |
| Arm location | both arms in the **same scope**: 98/98 |
| Arms fully mapped to P1.1 candidates | 94/98. The other 4 (case_52, 219, 541, 596) include refill or outside deliveries |
| Spend per arm | equal in both arms: **98/98** |
| Result state | 86 settled, 12 with a pending arm result |
| Outcomes per arm | min 8, median 82, max 225; 10 of 195 measured arms have < 20 |
| Secondary denominator per arm | min 25, median 469, max 1125; 2 arms < 30 |

**Grades** (`experiments.py`; 35 + 27 + 20 + 12 + 4 = 98):

| Grade | Count | Meaning |
|---|---|---|
| reliable | 35 (1 sample: case_01) | Verified randomization, single isolated change, settled, pooling verified if any |
| confounded | 27 (1 sample: case_32) | More than one element changed, or the handoff reports an extra difference |
| treatment_unverified | 20 | The treatment must be checked from the catalog or playback window |
| incomplete | 12 | A pending or unavailable arm result, or a check still open at the cutoff |
| contaminated | 4 | Refill, roster bypass, audience expansion, household overlap or repeat shoppers |
| assignment_unverified | 0 in data | Kept for completeness |

Because arm spend is equal in every comparison, cost per outcome ranks the arms exactly as outcome counts do, and the lift equals *q*_B/*q*_A − 1 [C].

---

## 2. `analyzed` entry: field derivation

| Field | Derivation | Confidence |
|---|---|---|
| `status` | `"analyzed"` for every visible comparison, whatever its grade. The grade changes the wording, not whether it is reported | [C] 2/2 samples; contract |
| `comparison_id` | `ComparisonAssessment.comparison_id` | [C] |
| `arms` | recorded arm IDs, e.g. `["arm_01", "arm_02"]` | [C] |
| `varied` | From `changed_element`: the attachment change ("video attached versus text only"), caption-line insertion, "product image changed in both cup composition and featured flavor" → `["flavor", "composition"]`; CTA difference; language. For `treatment_unverified`, read from the catalog (CTA and copy of each arm's ad) **and** the played windows (`video_segment_metrics`). Example: ab-test_249 is ad_192 "Learn More", window 0–3.9 s, against ad_193 "Install Now", window 0–10.0 s | [C] for the template phrases; [S] for the catalog and window extraction |
| `held_fixed` | Parsed list in `held_fixed`. "Both arms shared copy, CTA label, offer, audience, placement, delivery dates, and total arm spend" → `["copy", "CTA", "offer", "audience", "placement", "spend"]` | [C] (case_01) |
| `finding` | Template text from the arm metrics (§3) plus the grade-specific claim sentence (§4) | [C] structure |
| `arm_results` (additive) | Per arm: delivery IDs, spend, *q*, primary value and status, *n*/*d*, secondary value and status, `meets_limit` | [S]. The contract asks to "report the primary and secondary results for each arm … include spend and qualifying outcomes … or the counts behind a rate" |
| `causal_status` (additive) | The grade, plus the reasons | [S] |
| Pooled arm | List each delivery and report the combined result only when `pooling == "verified"` (9 comparisons); otherwise report per delivery and say pooling is not supported | [C] contract and experiments.py |

---

## 3. Arm metrics

- These are computed with the metric specification's formulas, per arm and not per candidate.
- When an arm equals one candidate (94/98), the numbers are identical to that candidate's metrics.
- For the 4 contaminated comparisons, the arm that includes outside deliveries is reported **per delivery**, and the outside delivery is labelled "outside the assigned roster or eligible scope" (for example case_219 delivery_541 in ineligible scope_139). They are never pooled into a credited figure [C].

Reported per arm:
- spend;
- *q* and the primary value;
- *n*/*d* and the secondary value;
- which arm meets the limit;
- which results are pending, with the expected date.

Differences: absolute *q*_B − *q*_A, relative lift *q*_B/*q*_A − 1, and the secondary difference in percentage points. Always label these as **observed** differences.

---

## 4. Claim levels: what each grade allows

| Grade | Observed difference | Causal credit | Required wording [S] |
|---|---|---|---|
| reliable | yes | Yes, for the single isolated element | "The randomized test isolates <element>: <arm> was $x vs $y per outcome; secondary a% vs b%." |
| confounded | yes | **No element credit**; full-ad comparison only | "<Arm B> beat <arm A> as tested, but <element 1> and <element 2> changed together, so the lift cannot be credited to either." (case_32: "Oolong's 50% lift applies to the still as tested. Both the flavor and cup count changed.") |
| treatment_unverified | yes, after reading the catalog or windows | Only if the inspection shows a single change and assignment is verified; otherwise as confounded | State what the catalog or windows show differs |
| incomplete | Settled parts only | No | "<metric> for <arm> is pending until <date>, after the decision deadline; today's booking cannot use it." (case_01 wording) |
| contaminated | Report the raw numbers labelled as contaminated | **No** | "Assignment was not clean (<reason, e.g. refill delivery under the treatment label>); the difference cannot be credited. A rerun with a fixed roster is needed." Propose a clean rerun when the question asks |

**Never:** "caused", "drove" or "proved" unless the grade is reliable. The validator (architecture §6) enforces a banned-phrase list by grade.

---

## 5. Statistics [C on inputs; U on reporting]

**Available:**
- **Outcome counts per arm.** Spend is equal, so a conditional binomial (Poisson rate) test of *q*_A against *q*_B is calculable.
- **Secondary *n*/*d* per arm.** A two-proportion comparison is calculable.

**Not available:**
- user-level data;
- variance of spend per outcome;
- impressions-level assignment counts (deliveries report impressions but not assigned subjects);
- pre-registration or multiple-testing information.

**Recommendation:**
- Do not emit p-values or confidence intervals by default. Samples never show them and the contract does not ask for them.
- When a question explicitly asks about significance or uncertainty (none found in the scored text by the probe [U]), emit a labelled, model-based figure that states its assumptions.
- **Always** emit sample sizes: *q* per arm, *d* per arm.
- Add a "small sample" caution when the smaller arm has *q* < 20 (10 arms) or *d* < 30 (2 arms). These thresholds are a reporting convention, not a decision rule [S].

---

## 6. `proposed` entries and feasibility

**Triggers** come from explicit question asks ("propose", "specify a follow-up", "draft a test", "recommend … for a future test", "give a clean comparison") and from P1.2 `followup_condition_met` (10 cases).

**Never propose a test when:**
- `followup_condition_not_met` (10 cases); or
- the question does not ask for a test and nothing in the evidence calls for one [S].

| Field | Rule | Source |
|---|---|---|
| `comparison_id` | `null` | contract [C] |
| `arms` | Short names: "current <element>", "<edit>" | samples [C] |
| `varied` | Exactly one element | statement: "isolate a change" [C] |
| `held_fixed` | Audience or scope, copy, CTA, offer, placement, dates, spend per arm, minus the varied element | samples [C] |
| `decision_rule` | "Switch if <primary> improves and <secondary> stays <op> <limit>% after both arms settle." Name the outcome event | 6/6 samples [C] |
| `estimated_cost_usd` | arms × per-arm media + one-time fees. Sources: question ("at least $24 of media per arm [+ $N setup]", 14 cases), offer ("reserve an experiment at $25 … each arm"), or slot quotes in `ad_limits.reason` (case_50/88: $22 per arm + $6 setup; case_433/459: Standard $28 / Accelerated $22 total) | [C] |
| `available_for_test_usd` | Rollout `unallocated_budget_usd` | case_636: 60, case_637: 30 [C] |
| `fits_budget` | cost ≤ available | [C] |
| `fits_deadline` | Only when a result date is given: start + ceil(needed ÷ per-day delivery) delivery days + review days ≤ the deadline, with the start as day zero | case_433 slot text; [S] arithmetic |
| `sample_size` (additive) | Needed per arm and available per arm, from slot quotes | [S] |

Unresolved [U]:
- Where a brief's "testing allowance" (for example "Up to USD 320 of the total") interacts with the per-request budget, the samples use only the rollout remainder. The proposal is to ignore the brief allowance for `fits_budget` and mention it if relevant.

---

## 7. Evidence references for comparisons

- **Analyzed:** the `ab-test_*` ID ("Boston video versus text comparison"), plus each arm's outcome and secondary report IDs, which already appear in the metric refs.
- **treatment_unverified:** add the `ad_*` IDs and `video-segment_*` IDs whose windows establish what played.
- **Proposed:** the `ad_*` or `video-segment_*` that motivated the edit, and the case ID for prices and limits.

---

## 8. Acceptance tests (for P2.2 and P2.4)

1. 98/98 visible comparisons produce exactly one `analyzed` entry. Cases without a comparison produce none.
2. No `finding` for a non-reliable grade contains a causal verb from the banned list.
3. Per-arm *q*, *c*, *n* and *d* equal P1.1 candidate aggregates for the 94 mapped comparisons.
4. Pooled arms are combined only where `pooling == "verified"`.
5. case_01 and case_32 findings carry the same numbers as the samples ($6/$9, 12%/4%; $36 per arm, 18 vs 12, $2/$3, 2%/3%, 50%).
6. case_636/637 feasibility fields equal the samples exactly (50, 60/30, true/false).
7. No `proposed` entry in the 10 `followup_condition_not_met` cases.
