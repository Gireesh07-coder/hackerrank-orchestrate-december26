# P2-F: Architecture Proposal and Implementation Roadmap

**Principles:**
- Deterministic by default.
- One evidence interpretation: P0, P1.1 and P1.2 are reused, never re-derived.
- Every emitted claim carries `source_id`s.
- No LLM or paid vision API in the decision path (D4 confirmed). Creative evidence comes from a reviewed, structured inspection file. Nothing model-generated decides money, eligibility, dates or constraints.

**Confirmed decisions (P2.0, approved by the user 2026-12-13).**

| ID | Decision | Where it applies |
|---|---|---|
| D1 | ROUND_HALF_EVEN for reported metrics; ROUND_HALF_UP for financial calculations at defined boundaries; unrounded values for threshold checks | `metrics.py` display, P1.1 `numeric.round_half_up`, P1.2 thresholds (§2) |
| D2 | Correct the four false creative holds (case_50, 88, 433, 459); add regression tests | Done in P2.0: P1.2 limit family `test_slot_terms` |
| D3 | Release a creative hold only when every explicit requirement clause has verified supporting evidence | `creative/inspection.py`, P1.2 inspection hook (§5) |
| D4 | Reviewed, structured creative inspection file; no paid vision API | `LedgerPerceiver` (§5) |
| D5 | Preserve historical actual metrics; add separately labelled projected booking metrics | `metrics.py` `projection` field (metric spec §2.2) |
| D6 | (contribution − incentive) × outcomes − spend only when the terms are supported, effective at the decision cutoff, and not double-counted | `metrics.py` net value (metric spec §2) |
- No new dependencies. ffmpeg and Pillow are already present.

---

## 1. Layering

```
P0 evidence (CaseEvidence) ─┐
P1.1 candidates ────────────┼─> P1.2 constraints ─> P1.3 optimizer ─┐
                            │                                       │
                            └──────────────┬────────────────────────┘
                                           v
P2  report/                  (new package: campaign_agent/report/)
  metrics.py        decision metrics per candidate          (deterministic)
  comparisons.py    analyzed + proposed comparisons          (deterministic)
  asks.py           question-ask templates and calculators   (deterministic)
  creative/
    windows.py      played windows, frame timestamps         (deterministic, ffmpeg)
    inspection.py   inspection records, clause verdicts      (perceiver pluggable)
    recommend.py    creative recommendations                 (deterministic over records)
  evidence_refs.py  source_id + detail generation            (deterministic)
  rationale.py      template rationale                       (deterministic)
  assemble.py       CaseReport -> output row                 (deterministic)
  schema.py         contract validator                       (deterministic)
evaluation/         per-case verdicts against independent checks
```

P2 modules **read** P1 objects and **never mutate** them. Releasing a creative hold (D3) is the one exception that touches a decision. It is a re-evaluation: `constraints.evaluate(ds, ev, inspections=…)` adds a `creative_prerequisite` PASS or FAIL result from an inspection record. That is a P1.2 extension, which needs approval and is planned for P2.5. Each part is described below.

---

## 2. `metrics.py`: decision metrics
- **Input:** `CaseConstraints` (which holds the `CandidateSet`), `OptimizationResult`, and the request.
- **Output:** `DecisionMetric` per candidate:
  - `primary {name, value, unit, status}`;
  - `secondary {name, value, unit, status, operator, limit, meets_limit, numerator, denominator}`;
  - `qualifying_outcomes`, `spend_usd`;
  - optional `other_secondary`, `projection`, `bound`;
  - `source_ids` per field.
- **Rules:** `p2_metric_specification.md` §2–3.
- **Pass/fail:** `meets_limit` is taken from P1.2's `secondary_threshold` and never recomputed separately (one decision). A unit test asserts that it equals an exact comparison.
- **Rounding (D1):** reported values use `Decimal` half-even quantize to 0.01, trailing zeros trimmed. Money settled at a financial boundary uses the existing P1.1 `round_half_up`. Thresholds are never checked on rounded values.
- **Projections (D5):** historical actuals stay in the core keys; projected booking metrics go only in a separate `projection` object labelled `status: "projected"`.
- **Net value (D6):** the contribution formula is computed only when the metric spec §2 conditions hold; otherwise `null` with a reason.

## 3. `comparisons.py`
- **Input:** `ComparisonAssessment` (P1.2), arm evidence (P0), inspection records (for treatment_unverified), the parsed asks, and the P1.3 unallocated budget.
- **Output:**
  - one `analyzed` entry per assessment;
  - `proposed` entries only on explicit triggers (`p2_comparison_specification.md` §6).
- **Wording:** a fixed sentence template per grade, and a banned causal-verb list for non-reliable grades.

## 4. `asks.py`: question-ask templates
- The same approach as `rules.py`: explicit regexes over directive sentences. Every template has a calculator (`p2_metric_specification.md` §6) and an output slot (rationale, finding or extra field).
- Unmatched directive sentences are recorded as `unanswered_ask`, so the evaluator can flag them. They are never guessed.

## 5. `creative/`
- **`windows.py`:**
  - the played window per delivery is [min start_ms, max end_ms] over visible segments;
  - frame timestamps are chosen inside the window (start, each segment boundary, midpoint);
  - extraction uses `ffmpeg -ss t -frames:v 1` into a cache directory keyed by sha256(media) + t.
- **`inspection.py`:**
  - splits requirement clauses from the question or limit reason;
  - resolves structured clauses deterministically: CTA equality, exact copy substring, copy language, played-window duration (for example "maximum 4-second slot");
  - sends visual clauses to a `Perceiver` interface.
- **Release policy (D3, confirmed):** a hold is released only when every explicit requirement clause in the governing text has a `verified` verdict with cited supporting evidence (asset ID, frame timestamp or image hash, and the observation). A clause that is `not_met` turns the hold into a rejection; a clause that is missing, `cannot_determine` or unreviewed keeps the hold. Visual suitability alone never releases a hold.
- **Perceivers (D4, confirmed):**
  - `NullPerceiver` (default): every visual clause returns `cannot_determine`, so the hold stays.
  - `LedgerPerceiver`: reads a reviewed, structured inspection file committed under `code/` (JSON: one record per asset and clause, with media sha256, frame timestamps or hashes, verdict, evidence text and reviewer). Records whose media hash does not match are ignored.
  - No vision-model or other paid API perceiver is built (D4).
- **`recommend.py`:** triggers and schema from `p2_creative_analysis.md` §6. A visual reference needs an inspection record.

## 6. `evidence_refs.py`, `rationale.py`, `schema.py`
- **Evidence refs:** the sample-derived templates (discovery §2.4).
  - Set: the case; funded scopes (all candidate scopes when the question is market-level); every metric report; funded deliveries plus **contrast deliveries**; active limits of funded pairs plus blocking limits mentioned in the rationale; comparison, ad and segment IDs that are used.
  - **Contrast selection** is deterministic: the candidate with the most clicks; the cheapest primary that failed the secondary; an ineligible-scope delivery when the question references it.
  - Checks: every `source_id` must exist in the dataset and be visible at `as_of`; no duplicates.
- **Rationale:**
  - 2–4 sentence templates: the decision, why the main alternative lost (contrast), the computed ask answer, and what would change the plan (pending date, test).
  - Kept within about 20–45 words to match the samples.
  - Purely deterministic. An LLM paraphrase is not recommended, because it risks unsupported claims.
- **Schema validator.** Checks:
  - the CSV header equals the provided `output.csv` header;
  - every `_json` cell parses as an array; `[]` when empty;
  - required keys per object;
  - status vocabulary; `null` versus `0`;
  - `meets_limit` ∈ {true, false, null} and consistent with value and status;
  - each allocation's ad and scope also appear in `decision_metrics`;
  - every `source_id` mentioned in a recommendation also appears in `evidence_refs`;
  - `comparison_id: null` exactly for proposed entries;
  - test-feasibility fields only when prices are given;
  - one row per scored case ID.

## 7. Evaluator (`code/evaluation/`)
An independent per-case verdict for `evaluation.md`, re-using the P1.3 verifier plus P2 checks:
- **Evidence:** cited IDs exist, are visible at the cutoff and belong to an eligible scope (or are flagged as contrast or benchmark).
- **Reasoning:**
  - metric values recomputed independently from raw tables;
  - comparison wording consistent with the grade;
  - test cost and timing arithmetic recomputed;
  - creative claims backed by inspection records.
- **Decision:** the P1.3 verifier (budget, caps, eligibility, secondary, optimality).
- **Verdict:** pass / pass-with-warnings / fail, with reasons. One per scored case.

---

## 8. Roadmap and acceptance criteria

| Sub-phase | Scope | Acceptance criteria |
|---|---|---|
| **P2.0** Decisions and patches (done) | D1–D6 confirmed and recorded; D2 P1.2 limit-family fix (test-slot quotes) with regression tests | Done: only case_50, 88, 433, 459 change (per-case digest diff over 537 cases); verdicts 902 / 348 / 127 (was 898 / 348 / 131); 203 tests pass |
| **P2.1** Metrics and evidence refs | `metrics.py`, `evidence_refs.py` | 37/37 samples: metric entry set equal; primary and secondary values equal under D1 (270/270); `meets_limit` 270/270; secondary and outcome report IDs cited, matching the sample sets (36–37/37). All 500 scored cases emit 1107 entries. Deterministic digest |
| **P2.2** Analyzed comparisons | `comparisons.py` (analyzed) | 98/98 entries; the case_01 and case_32 numbers match the samples; banned-phrase test passes for all non-reliable grades; contaminated arms never pooled |
| **P2.3** Asks and rationale | `asks.py`, `rationale.py` | Ask-template inventory over the 500 questions, with unmatched sentences listed. Sample rationales contain the same computed numbers (case_03, 04, 05, 06, 07, 34, 636, 637). Word count 15–60 |
| **P2.4** Proposed tests and feasibility | `comparisons.py` (proposed) | Samples: 6/6 proposed entries present; case_636/637 feasibility fields exact. A10: proposals only where the condition is met (10). `fits_deadline` arithmetic tested on case_433 (Standard fails Feb 26 > 25; Accelerated fits) |
| **P2.5** Creative inspection and recommendations | `creative/*`, the reviewed inspection file, the P1.2 inspection hook (approved) | With `NullPerceiver`, outputs are unchanged from P2.4 (no hold released). With the `LedgerPerceiver`, every released hold has a clause-complete record; case_639 stays unfunded; case_249 / 394 / 71 / 192 / 78 / 588 resolve as in `p2_creative_analysis.md` §3. Each sample creative recommendation is reproduced with a reference and `source_id` |
| **P2.6** Assembly, schema and evaluator | `assemble.py`, `schema.py`, the evaluation runner | The validator passes on all 537 rows (sample rows compared with `sample_output.csv`); `evaluation.md` has one verdict per scored case. `output.csv` generation stays gated on explicit approval |

**Determinism and audit:**
- The run digest covers inputs, P1 digests and the P2 outputs.
- Frame caches and inspection ledgers are hashed.
- No model calls are made in the run path (D4); `usage_report.md` records the run's model token usage and cost as zero.

---

## 9. Risks of this design

- **Template coverage.** Ask and claim templates may miss question phrasings. Mitigation: unmatched directive sentences are surfaced (not guessed), and their coverage is a tracked metric.
- **Perception dependency (D4).** Without a reviewed inspection file, the G1–G4 cases keep their holds. Correct but low-scoring. The inspection file's coverage and review status are tracked.
- **Additive keys** (`arm_results`, `projection`, `other_secondary`) are allowed by "add … fields when the request calls for them", but an evaluator might ignore them. The core keys always carry the essential numbers.
