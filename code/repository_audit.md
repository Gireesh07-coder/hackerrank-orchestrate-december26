# Repository Audit: HackerRank Orchestrate, December 2026 ("Are the Campaigns Working?")

Audit date: 2026-12-12. Repository: `Gireesh07-coder/hackerrank-orchestrate-december26`, branch `claude/gracious-volta-wxwujm`, HEAD `44cc3a7`.
Scope: read-only analysis. No application code was written. No dependencies were installed.

**Legend.** Items marked **[V]** are *verified*: I checked them directly against files or data with a query. Items marked **[H]** are *hypotheses*: inferences that fit the evidence but haven't been proven against the hidden scorer. Items marked **[R]** are *recommendations*.

---

## 0. Executive summary

- **[V]** The sample allocations follow a deterministic rule that a short script reproduces exactly for **37/37** sample cases, matching every ad, scope and dollar amount plus `unallocated_budget_usd`. The rule is in §4.1. The script was audit-only and is kept outside the repository at `/tmp/claude-0/s/025169876845/scratchpad/solver.py`.
- **[V]** The 500 scored requests are much harder than the 37 samples. They have 246 question templates against 37 one-off sample questions. Other differences:
  - 142 cases have ad limits that are not yet active at `as_of`; no sample has any.
  - 53 cases have outcome reports published after the cutoff; no sample has any.
  - 96 cases include a completed A/B test, against 2 samples.
  - 73 cases have eligible scopes with no scope cap; no sample has any.
  - Business rules are often written only in the question text (shared caps, dated cap changes, minimum-outcome thresholds, reservation pricing, contribution terms) or in the free-text `ad_limits.reason` and `measurement_definition` fields.
- **[R]** Architecture: a **deterministic core** that does retrieval, temporal filtering, metrics, eligibility and allocation, plus an **LLM layer** that parses the question into constraints and writes the narrative and creative fields. A **deterministic evaluator** re-derives every number.
- **[V]** No LLM SDK is installed (`anthropic` and `openai` are absent). No solution API key is present in the environment. `ffmpeg`/`ffprobe`, Pillow, numpy, pandas and pydantic are available.

---

## 1. Repository architecture

### 1.1 Files

| Path | Status | Notes |
|---|---|---|
| `AGENTS.md` | [V] present | Logging contract (`log.txt`) and run-completion checklist |
| `problem_statement.md` | [V] present | Task, inputs, output contract, evaluator requirements |
| `README.md` | [V] present | Quick start (`python3 code/main.py`), packaging, scoring summary |
| `SUBMISSION.md` | [V] present | The three uploads: `code.zip`, `output.csv`, `chat_transcript.zip` |
| `agent_trace_instructions.md` | [V] present | How to export coding-agent traces into `agent-trace.zip` |
| `code/main.py` | [V] **empty (0 bytes)** | Entry point expected by README |
| `code/evaluation/main.py` | [V] empty | Evaluator stub |
| `code/evaluation/evaluation.md` | [V] empty | Must become one verdict per scored case |
| `code/evaluation/usage_report.md` | [V] empty | Must become the token and cost report for the final full run |
| `dataset/` | [V] present | Kickoff inputs; must stay unmodified (AGENTS.md) |
| `log.txt` | [V] created this turn | Append-only development transcript; keep out of version control |

There is no `.gitignore`; commit `20b20e6` removed it. **[R]** Before generating outputs, keep `log.txt`, `output.csv`, `code.zip`, `chat_transcript.zip`, `agent-trace/` and `submission-stage/` out of commits by hand, or add a local exclude in `.git/info/exclude`, which isn't committed.

### 1.2 Dataset inventory **[V]**

| File | Rows | Notes |
|---|---|---|
| `marketing_requests.csv` | 500 | Scored. `case_id` values are in case_36…case_643 and are disjoint from the samples |
| `sample_marketing_requests.csv` | 37 | case_01…case_35, case_636, case_637 |
| `sample_output.csv` | 37 | Worked plans, one per sample |
| `output.csv` | 0 | Header only |
| `output_json.md` | n/a | JSON field guide |
| `campaign_briefs/*.md` | 30 | One per campaign (campaign_01…campaign_30) |
| `media/` | 88 files | 39 brand folders: 60 JPEG and 28 MP4, about 23 MB. Includes peer brands such as Dunkin', Meesho, New Balance, Best Buy, Lindt and Anker soundcore |
| 8 SQLite DBs | see §2 | All pass `PRAGMA integrity_check`. Each DB holds one table named after the file |

### 1.3 Request columns **[V]**

`case_id, campaign_id, question, as_of, decision_deadline, budget_usd, objective, success_event, outcome_value_usd, incentive_cost_usd, secondary_metric, secondary_operator, secondary_limit_pct`

| Column | Scored-set distribution |
|---|---|
| `objective` | `cost_per_outcome` 418, `net_value` 52, `max_confirmed_outcomes` 30 |
| `secondary_operator` | `<=` 490, `>=` 10 (`>=` is used for success/verification-rate floors) |
| `outcome_value_usd` | Populated in 36 cases (values 26 or 42). The other `net_value` cases take per-ad contribution from the question text or `ad_limits.reason` |
| `incentive_cost_usd` | Populated in 10 cases. It is subtracted per outcome in net-value projections (see case_59) |
| `budget_usd` | 18 distinct values, mostly 120–200. Format varies (`180.0` in the samples, `125` in the scored set). Sample case_34 has a budget of 0 |
| `as_of` / `decision_deadline` | The deadline is 2–4 days after `as_of` |
| `success_event` / `secondary_metric` | Always match an `outcome_reports.event` / `secondary_reports.metric` in the case's deliveries (500/500) |

---

## 2. Database schema inventory **[V]**

### `case_scopes` (1,239 rows)
`scope_id PK, case_id, country, region, audience, platform, channel, device, os, language, age_band, eligible (0/1), max_spend_usd`

- There is a CHECK constraint: a client scope has `case_id` and `eligible` set, while a peer scope has `case_id`, `eligible` and `max_spend_usd` all NULL. There are **45** peer scopes.
- Each scope belongs to exactly one case (`scope_id` is the primary key). All 537 cases have scopes, with 1–4 per case.
- Rows in client scopes: ineligible 468 (cap always NULL); eligible with a cap 646; **eligible with NULL cap 80**, spread across 73 scored cases.
- An ineligible scope often matches an eligible one by **city name but differs in another dimension** (age band, OS, language, country). For example, IKEA scope_35 is Chicago 18–24 Android and ineligible, while scope_40 is Chicago 18+ and eligible.

### `ads` (221 rows)
`ad_id PK, campaign_id, ad_copy, cta, media_path, ad_source ('campaign'|'peer'), brand`

- 207 campaign ads and 14 peer ads. 8 ads have an empty `media_path` (text-only, for example Starbucks ad_12).
- Several variants share one media file and differ only in copy or CTA (for example ad_13, ad_146, ad_15, ad_192 and ad_193 all use `scheduled-pickup-….mp4`).

### `delivery_report` (2,155 rows)
`delivery_id PK, scope_id, delivery_date, impressions, clicks, interactions, video_starts, spend_usd, ad_id`

- 2,110 rows are in client scopes and 45 in peer scopes; 2,110 rows use campaign ads and 45 peer ads.
- Usually one delivery per (scope, ad), with 10 pairs that have two. No delivery is dated after its case's `as_of`.
- `video_starts` is NULL for non-video ads.

### `outcome_reports` (4,571 rows)
`report_id PK, delivery_id, event, stage ('funnel'|'outcome'), count, reported_on, settles_on, measurement_definition; UNIQUE(delivery_id, event, reported_on)`

- If `settles_on` is set, then `count` is NULL, which means pending (62 rows).
- 165 (delivery, event) pairs have 2 reports and 2 pairs have 3. These are snapshot series in which a later report supersedes an earlier one.
- 522 rows have a `measurement_definition`. Common values include:
  - "Qualification review still open for this cohort." (60)
  - "Final unique qualifying outcomes after reconciliation." (60)
  - "Final attributed outcome for the randomized placement pilot…" (60)
  - "Tracked starts of the next step in the peer exercise." (28)
  - "**Dashboard placeholder.** The signed qualifying outcome report controls the decision." (20)
  - "Session denominator… **The final day is incomplete.**" (19)
  - "Signed review replacing the cumulative snapshot…"
  - "Paid outbound clicks. Reporting window…"

### `secondary_reports` (2,193 rows)
`report_id PK, delivery_id, metric, numerator, denominator, window_days, reported_on, settles_on`

- If `settles_on` is set, then `numerator` is NULL, which means pending (77 rows). The denominator is still known while pending.
- 75 (delivery, metric) pairs have 2 reports (pending, then settled) and 1 pair has 3.
- `numerator` must lie in 0..`denominator`. A zero denominator is allowed and means `unavailable`.

### `ad_limits` (792 rows)
`limit_id PK, scope_id, ad_id, max_spend_usd, remaining_capacity, effective_on, reported_on, reason`

- 774 rows have only `max_spend_usd`; 18 have both a spend and a `remaining_capacity` (fulfillment/stock units).
- In 68 rows `effective_on ≠ reported_on`: the limit is published before it takes effect.
- 230 (scope, ad) pairs have one limit, 20 have two and 174 have three. These are time series: earlier provisional, current signed, next window.
- `reason` carries decision-critical text, for example:
  - "Not approved for the current booking"
  - "Signed indivisible booking … one market"
  - "Signed account finance terms … Contribution is $9.20 per qualifying order … before the per-order incentive"
  - "The creative names the other market's parlour" (cap 0)

### `ab_tests` (210 rows)
`comparison_id, arm_id, delivery_id, assignment_method, changed_element, held_fixed, reported_on; PK(comparison_id, arm_id, delivery_id)`

- 98 comparisons, each with 2 arms. 182 arms map to one delivery; 14 arms map to two deliveries, which need pooling.
- `changed_element` and `held_fixed` are prose that describes what was varied and kept constant. Examples: "Added an opening line…" (48), "CTA changed from 'Learn More' to 'See Details'". Some say "Use the ad catalog and the delivery playback window to verify the treatment."
- All A/B `reported_on` dates are ≤ `as_of` for the scored cases that reference them.

### `video_segment_metrics` (594 rows)
`segment_report_id PK, delivery_id, segment_start_ms, segment_end_ms, playbacks_at_start, playbacks_at_end, cta_clicks, reported_on`

- Covers 270 video deliveries with 2–4 contiguous segments each. Offsets are measured from the start of the original video.
- Only 17 sample cases and 26 scored cases have segments.

---

## 3. Data relationships **[V]**

```
marketing_requests.case_id ──1:N── case_scopes.case_id ──1:N── delivery_report.scope_id
marketing_requests.campaign_id ── campaign_briefs/<brand>.md ("Campaign ID" line) ── ads.campaign_id
delivery_report.ad_id ── ads.ad_id ── ads.media_path → dataset/media/...
delivery_report.delivery_id ──1:N── outcome_reports / secondary_reports / video_segment_metrics / ab_tests
ad_limits.(scope_id, ad_id) ── caps one variant in one scope
peer: case_scopes(case_id NULL) ─ delivery_report ─ ads(ad_source='peer')
```

- The brief file name is the brand slug. Map it to `campaign_id` by parsing the "**Campaign ID** `campaign_NN`" line in each brief.
- The 45 peer deliveries attach to scopes with a NULL `case_id`, so a peer benchmark can't be reached from `case_id`. Reach it through `ads.campaign_id` with `ad_source='peer'`, or through a delivery ID named in the question ("Use delivery_1977 as the reference extract").
- Some "reference extract" deliveries in the question belong to an **ineligible client scope** and report only a funnel event (case_46: `delivery_1963` reports only `outbound_click`). They are deliberately unusable as a qualifying-outcome benchmark.

---

## 4. Business decision logic

### 4.1 Allocation rule reproduced from the samples **[V] 37/37 exact**

For each case:
1. Take scopes with `case_id = case` and `eligible = 1`. Ineligible scopes are never funded and never appear in `decision_metrics_json`.
2. For each (ad, eligible scope) pair that has deliveries, sum `spend_usd` and the latest visible (≤ `as_of`) `count` of the request's `success_event`. Sum the secondary numerator and denominator from the latest visible report of the request's `secondary_metric`.
3. Compute the metrics:
   - `cost_per_outcome` = spend / outcomes, rounded to 2 decimals.
   - `net_value` = outcomes × `outcome_value_usd` − spend (case_12: 16 × 26 − 73 = 343 [V]); ranked by net value per spend dollar (case_12: $5.39 against $4.70).
   - `max_confirmed_outcomes`: the value is the outcome count; ranked by outcomes per dollar [H, matches its 1 sample].
   - Secondary rate = 100 × numerator / denominator, rounded to 2 decimals. `meets_limit` is evaluated with the operator.
4. **Fundable** means the secondary rate is *confirmed* and meets the limit. If the secondary is pending (numerator NULL at `as_of`), the pair is *not* funded and gets `meets_limit: null`, even when its CPO is attractive (case_01 Seattle ad_12, case_02 ad_02/ad_04).
5. Rank the fundable pairs across the whole case by objective, best first. Allocate greedily: each amount is the minimum of the remaining budget, the remaining room in the scope (`case_scopes.max_spend_usd`) and the active `ad_limits.max_spend_usd` for that (scope, ad). **Several ads can share a scope.** When an ad limit leaves room in its scope, the next-best fundable ad fills the room (case_16, case_26).
6. `unallocated_budget_usd` = budget − Σ allocations. It is reported as an int in the samples. Budget is the binding constraint in 10 of 37 samples.
7. `decision_metrics_json` contains **exactly one entry for every (ad, eligible scope) pair with deliveries** (37/37 [V]). It includes failing and pending pairs, so the reviewer can see why they were rejected.

### 4.2 Extra rules present in the scored set (from question text and data) **[V] present / [H] interpretation**

| Rule | Where it lives | Example |
|---|---|---|
| Shared cap across several ads | Question text | case_82: "The shared cap covers ad_135 and ad_136 together… effective on 2026-10-05 is $110" |
| Dated cap series: use the latest effective ≤ `as_of` | Question text and `ad_limits` | case_82: ad-limit_489 $84 (09-29) is superseded by ad-limit_490 $72 (10-05); ad-limit_492 $125 is effective 10-10, after `as_of` 10-06, so ignore it |
| Minimum outcomes before funding an "unproven" option | Question text | case_43: "Require at least 9 confirmed outcomes" |
| Full-budget alternative reservations, at most one | Question text | case_59: "reservations are full-budget alternatives. Use at most one…" |
| Projected outcomes = floor(price × hist_outcomes / hist_spend) | Question text | case_59: ad_101 floor(135 × 160 / 1024.2) = 21 → 21 × (9.20 − 0.55) − 135 = **$46.65**; ad_102 floor(135 × 220 / 1024.2) = 29 → 29 × (6.30 − 0.55) − 135 = **$31.75** → book ad_101 [H on exact expected answer] |
| Per-ad contribution terms | `ad_limits.reason` or question | "Signed account finance terms … $9.20 per qualifying order"; "Next-cycle finance revision … Not approved for the current booking" |
| Indivisible booking | `ad_limits.reason` | "Signed indivisible booking for the next flight: $N total, one market" means all-or-nothing |
| Fulfillment/stock capacity | `ad_limits.remaining_capacity` | Units available. Spend cap ≈ capacity × CPO [H]; in the samples it was never binding |
| Creative legality caps | `ad_limits` with `max_spend_usd = 0` | "The creative names the other market's parlour" |
| Placement-approval content requirements | Question text | case_61: "requires the shipped creative to use football-season first-app-session explainer"; needs ad copy or media inspection |
| Exactly-at-limit edge | Operator semantics | "a result exactly at the quality floor": `>=` and `<=` are inclusive |
| Test feasibility | Question text | "at least $24 of media per arm", "$25 of media for each arm", fees, review dates |
| Superseding or placeholder outcomes | `measurement_definition` | Use signed and reconciled reports. Ignore "Dashboard placeholder", proxy funnel events and incomplete-day denominators [H] |
| Ineligible look-alike scope | `case_scopes` | case_02: the 30 Chicago requests come from scope_35 (18–24), which is ineligible |
| No scope cap on an eligible scope | `case_scopes.max_spend_usd` NULL | 73 cases. The cap must come from `ad_limits` or the question; otherwise only the budget limits it [H] |

### 4.3 Creative and comparison logic (from the samples) **[V]**

- Video edits cite the segment with the highest CTA clicks per 100 starting playbacks:
  - case_34: the 00:04–00:07.8 selector shot has 29 / 549 = 5.28 per 100, against 0.71 for the opening.
  - case_01: segment 00:03–00:04 (video-segment_02, 36 clicks from 690 starts).
  - The timestamp format is `MM:SS–MM:SS` with an en dash; fractional seconds are allowed (`00:07.8`).
- A/B credit rule: when more than one element changed (case_32: flavor *and* cup count), report the result for the full ads and propose a follow-up that isolates the element.
- Peer benchmark: reject it when the goal, audience, measurement window or offer differ (case_33: Meesho's free delivery was bundled with a first-order discount). Peer creative can still inspire a test idea.
- A proposed test keeps the rollout allocation unchanged. Its cost does **not** reduce `unallocated_budget_usd`; instead `available_for_test_usd` = unallocated (case_636: 60; case_637: 30, `fits_budget: false`).

---

## 5. Temporal evidence rules

| # | Rule | Status |
|---|---|---|
| T1 | A record is visible iff `reported_on ≤ as_of`, inclusive. A report dated exactly `as_of` is used (case_01: secondary-report_04, `reported_on` = `as_of`, pending) | [V] |
| T2 | Use only deliveries with `delivery_date ≤ as_of`. All deliveries satisfy this, so the filter is a safety net | [V] |
| T3 | When a (delivery, event) or (delivery, metric) has several visible reports, the latest visible report wins. Reports after the cutoff are invisible, even if they settle the value (case_01: secondary-report_05 dated 06-08 is ignored) | [V] |
| T4 | A visible report with `settles_on` set and NULL count is **pending**: status `pending`, value `null`, `meets_limit: null`, not fundable | [V] |
| T5 | If `settles_on > decision_deadline`, the pending result cannot change today's booking. Say so in the rationale (case_01: "arrives Jun 8, a day late") | [V] |
| T6 | An `ad_limits` row applies iff `reported_on ≤ as_of` **and** `effective_on ≤ as_of`. Among applicable rows for one (scope, ad), the latest `effective_on` wins. A row published before the cutoff that takes effect later is for the next window, so ignore it for current spend (142 scored cases have such rows) | [V] data / [H] rule |
| T7 | Dated terms in the question ("published and effective on 2026-12-15") apply only if the date is ≤ `as_of`. Some scored questions cite terms dated after `as_of`; for example, case_36 has `as_of` 12-16 and terms dated 12-15, so they apply | [H] |
| T8 | A/B comparisons and video segments are usable iff `reported_on ≤ as_of` | [H] (no counter-example exists) |
| T9 | Campaign briefs give the decision deadline relative to the cutoff (48h / 72h / 3 days). `decision_deadline` in the request is authoritative | [V] |
| T10 | Test timing: `fits_deadline` is included only if the request gives a date for using the result. The timing must count delivery days plus the reporting lag: outcome reports arrive about 3 days after delivery, and secondary reports arrive `window_days` after that. Starbucks has a 7-day uninstall window, IKEA a 3-day window | [V] guidance / [H] lag model |
| T11 | Contract and limit series sometimes use "published" and "effective" dates that differ (68 limit rows) | [V] |

---

## 6. Output contract

### 6.1 CSV **[V]**
Header, exactly: `case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale`

- 500 data records, one per scored `case_id`.
- UTF-8 with LF line endings.
- Compact, single-line JSON in each JSON cell. Use the `csv` module with standard quoting.
- Every `_json` cell is an **array of objects**; `[]` when empty.
- Use `null` for pending or undefined values and `0` for a measured zero.
- The file must be produced by running the solution. Hand edits are forbidden.

### 6.2 JSON schemas: required fields from the guide, plus fields the samples add

**allocations_json** item:
```json
{"ad_variant_id": "ad_12", "scope": {"scope_id": "scope_110"}, "allocation_usd": 55}
```

**decision_metrics_json** item. The samples add `spend_usd` and `qualifying_outcomes` (266/270 entries); four entries add `numerator`/`denominator` inside `secondary`:
```json
{"ad_variant_id": "ad_04", "scope": {"scope_id": "scope_40"}, "spend_usd": 75.0, "qualifying_outcomes": 19,
 "primary": {"name": "cost_per_outcome|net_value|max_confirmed_outcomes", "value": 3.95, "unit": "USD|count", "status": "confirmed|pending|unavailable|partial_window|projected"},
 "secondary": {"name": "<secondary_metric>", "value": 5.0, "unit": "percent", "status": "...", "operator": "<=|>=", "limit": 8.0, "meets_limit": true, "numerator": 1, "denominator": 20}}
```
- `primary.name` equals the request `objective`. Units: `USD` for cost_per_outcome and net_value, `count` for max_confirmed_outcomes.
- When pending, set `value: null` and `meets_limit: null`.

**creative_recommendations_json** item:
```json
{"ad_variant_id": "ad_13", "element": "video opening", "proposed_change": "...", "reference": "00:03–00:04", "reason": "...", "source_id": "video-segment_02"}
```
- `ad_variant_id` is `null` for a new creative with no base variant.
- `reference` holds a timestamp, image detail or exact line of copy. `reason` and `source_id` are optional but appear in 4 of 7 sample items.
- New-creative briefs should describe the scene, headline or copy and CTA.

**comparisons_json** item:
- Analyzed:
  ```json
  {"status": "analyzed", "comparison_id": "ab-test_01", "arms": ["arm_01", "arm_02"], "varied": [...], "held_fixed": [...], "finding": "..."}
  ```
- Proposed:
  ```json
  {"status": "proposed", "comparison_id": null, "arms": ["...", "..."], "varied": [...], "held_fixed": [...], "decision_rule": "...",
   "estimated_cost_usd": 50, "available_for_test_usd": 60, "fits_budget": true, "fits_deadline": true}
  ```
- `arms`, `varied` and `held_fixed` are lists of strings.
- The cost and feasibility fields appear only when the request gives prices. `fits_deadline` appears only when the request gives a date for using the result. Add sample sizes and timing when they affect feasibility.
- An analyzed `finding` must report each arm's primary and secondary results, which arms met the limit, what is still pending, and the spend and outcomes or counts needed to check the numbers. Pool multi-delivery arms when that is justified.

**evidence_refs_json** item: `{"source_id": "...", "detail": "..."}`. Source ID namespaces seen in the samples, with counts [V]:

| Prefix | Count | Use |
|---|---|---|
| `case_NN` | 37, always first | Budget, cutoff, limit |
| `scope_NN` | 67 | Eligibility and cap |
| `delivery_NN` | 78 | Spend, impressions, clicks |
| `outcome-report_NN` | 269 | Qualifying outcome count |
| `secondary-report_NN` | 270 | Rate counts, or "pending, expected <date>" |
| `ad-limit_NN` | 10 | Ad-specific cap |
| `ad_NN` | 15 | Copy or CTA line |
| `video-segment_NN` | 4 | Timestamp evidence |
| `ab-test_NN` | 2 | Comparison |

[H] Briefs are cited through `case_*`; no sample cites a brief file. [H] Media files are cited through the `ad_*` that owns them.

**rationale**: 1–4 plain sentences. They cover the choice, why rejected options fail (limit, pending, ineligible), how the budget reconciles, and the test plan.

### 6.3 Rounding conventions [V]
- Metrics are rounded to 2 decimal places.
- Allocations are whole dollars in all samples; scope and limit caps are whole numbers there.
- [H] Keep cents when a computed cap is fractional, for example capacity × CPO.

---

## 7. Sample case analysis

| Case | Pattern | Key lesson [V] |
|---|---|---|
| case_01 Starbucks | Completed A/B test, pending secondary, ad limit | The cheaper video fails the uninstall limit (12% > 10%), so fund the text ad, capped at $55 by ad-limit_01. That leaves $15 of Boston room unused because the only alternative fails. The Seattle text result is pending until 06-08, after the deadline. Fund the video in Seattle up to the $110 cap. Unallocated $15. Propose an opening-shot test citing video-segment_02 at 00:03–00:04 |
| case_02 IKEA | Ineligible look-alike scope | The 30 requests come from delivery_20 in scope_35 (Chicago, 18–24), which is ineligible. Fund ad_05 in NYC ($2.74, 5%) and ad_04 in Chicago ($3.95, 5%), each $77. Unallocated $17. No comparisons |
| case_03 Target | `max_confirmed_outcomes`, tolerance arithmetic | A 6% limit fails at 6.67%; it passes only at ≤ 6%. Twin Cities is closed. Book only the Chicago slot ($73). Unallocated $112 |
| case_12 B&N | `net_value` per dollar ordering | Rank by net per spend dollar, not by total net |
| case_16 / case_26 | Ad limit below scope room | A second ad fills the remaining scope room |
| case_27 Bose | `net_value` sensitivity | Each reversed order costs `outcome_value_usd` |
| case_30 Cursor | Proposed copy test | `creative_recommendations` without a reference; decision rule names both metrics |
| case_32 CHAGEE | Confounded A/B (flavor + cup count) | Credit the full ad, not cup count; propose an isolating test |
| case_33 Flipkart / Meesho | Peer benchmark rejected | Bundled incentives make the peer benchmark unfair; borrow the idea only |
| case_34 Starbucks | Budget 0 | Empty allocations; creative and test only; CTA clicks per 100 playbacks per segment |
| case_636 / case_637 Copilot | Test cost against leftover budget | `estimated_cost_usd` = 2 × per-arm price; `available_for_test_usd` = unallocated; `fits_budget` true or false |

**How the worked plans were produced [H, strongly supported]:**
- A programmatic generator, not hand analysis. Evidence:
  - The deterministic rule above reproduces 37/37 allocations.
  - `decision_metrics_json` enumerates exactly the eligible (ad, scope) pairs in every case.
  - `evidence_refs_json` follows fixed templates in a fixed order: case, then scope, then outcome/secondary per pair, then delivery. Examples: "Kit request rejection rate was 1 of 14 over 3 days."; "… is pending. Expected Jan 18."
  - Every case's first ref is `case_id`.
- The rationale, finding and creative text read as templated or edited prose layered on top of the computed facts.
- Scored cases were probably generated from 246 parametrized templates with planted traps: post-cutoff reports and limits, superseding reports, placeholders, look-alike scopes, shared caps.

---

## 8. Evaluation strategy

### 8.1 What the official scorer appears to reward or penalize (README "Evaluation" plus the problem statement)

| Rewarded | Penalized |
|---|---|
| Funding only eligible scopes, ads and channels | Funding an ineligible scope or look-alike audience |
| Allocations reconciled to the budget, `unallocated` = budget − Σ | Over-budget totals, scope or limit overruns, unexplained leftovers |
| Respecting the secondary limit; pending means not proven | Funding a pair whose secondary fails or is pending |
| Using only evidence available at `as_of` | Using post-cutoff reports or limits, or not-yet-effective terms |
| Metrics computed from the right records (success event, latest visible snapshot) | Using funnel or proxy events, placeholders, or superseded snapshots |
| A/B credit only for the isolated element; both arms reported | Crediting a single element in a confounded test |
| Proposed tests with arms, held-fixed set, decision rule on both metrics, cost and timing when given | Test cost taken out of `unallocated`; missing `fits_budget` / `fits_deadline` |
| Exact citations (IDs, timestamps, copy lines) | Uncited or fabricated IDs |
| Peer benchmark used only when comparable | Using a peer number as a target when goal, audience or window differ |
| Structural validity (header, 500 rows, arrays of objects, null vs 0) | Parse failures, missing cases |

[H] Scoring is likely a mix: deterministic checks on allocations, unallocated and metric values against a hidden reference, plus a rubric or LLM judge for creative, comparison and rationale quality.

### 8.2 Our evaluator (required deliverable `evaluation/evaluation.md`) [R]

Write one verdict per scored case (PASS / WARN / FAIL), with reasons and the agent steps it relied on. Checks:
1. **Structure**: header, row count, case coverage, JSON parse, required keys, enum values, null vs 0.
2. **Evidence**: every `source_id` exists in the DB, belongs to this case's scopes or campaign (or is a named peer), and has `reported_on ≤ as_of`. Required refs are present: case, funded scopes, outcome and secondary reports for funded pairs, active limits, and A/B tests touching case deliveries.
3. **Reasoning**: recompute every decision metric from raw records and compare; check that A/B findings quote the correct arm numbers; check that segment timestamps match `segment_start_ms`/`end_ms`.
4. **Decision**:
   - Each allocation is in an eligible scope.
   - Σ per scope ≤ scope cap, Σ per (scope, ad) ≤ active limit, shared caps respected, Σ ≤ budget.
   - `unallocated` = budget − Σ.
   - Every funded pair has a confirmed secondary that meets the limit.
   - The allocation is optimal under the objective (compare with the independent reference solver).
   - Test cost checks: `estimated_cost_usd`, `available_for_test_usd` = unallocated, `fits_budget`.
5. **Regression**: run on the 37 samples and diff against `sample_output.csv` (allocations exact, metrics within 0.01).

---

## 9. Technical risks

| # | Risk | Severity | Mitigation [R] |
|---|---|---|---|
| R1 | Samples under-represent the scored traps (post-cutoff limits in 142 cases, superseding reports in 53, 96 A/B tests, 73 uncapped scopes, 246 templates) | High | Build trap detectors and test against hand-checked scored examples per template, not just the samples |
| R2 | Critical constraints are written only in free text (question, `ad_limits.reason`, `measurement_definition`) | High | LLM extracts constraints into a typed schema (pydantic); deterministic code applies them; the evaluator flags unparsed numbers or dates in the question |
| R3 | No API key or LLM SDK in this environment | High | Confirm the provider and key with the user; keep the LLM optional, with a deterministic fallback for numbers and templated prose |
| R4 | LLM nondeterminism and arithmetic errors | Medium | Do all arithmetic in code; temperature 0; cache by case hash; LLM only selects and phrases |
| R5 | Cost and tokens for 500 cases | Medium | Compact evidence packs (pre-computed tables, not raw rows); batch by campaign; prompt caching for brief and schema; log usage per call for `usage_report.md` |
| R6 | Media interpretation (28 MP4, 60 JPEG) | Medium | Only 26 scored cases have segments; extract frames at segment bounds with ffmpeg; pre-compute captions once per media file and cache; images through a vision model, or text-only fallback using copy and CTA |
| R7 | Ambiguous semantics: `remaining_capacity`, NULL scope cap, `>=` metrics, rounding, indivisible bookings | Medium | Document each assumption; make the evaluator emit WARN, not FAIL, on ambiguous ones |
| R8 | Ties in ranking, and multiple deliveries per pair (10 pairs) | Low | Stable tie-break (secondary margin, then outcomes, then ad_id); pool spend and counts |
| R9 | Over-long JSON cells or CSV quoting bugs | Low | Use the `csv` writer; `json.dumps(separators=(',', ':'), ensure_ascii=False)`; validate by re-parsing |
| R10 | Submission hygiene (no `.gitignore`, log and outputs must stay uncommitted) | Low | Local `.git/info/exclude`; staging directory for `code.zip` |

---

## 10. Recommended architecture [R]

```
code/
  main.py                  # CLI: python3 code/main.py [--requests ...] [--out output.csv] [--no-llm]
  agent/
    data.py                # read-only SQLite access, brief parser, media index
    temporal.py            # visibility (T1–T11), latest-snapshot, active-limit resolution
    tools.py               # agent tools: get_brief, get_scopes, get_deliveries, get_outcomes,
                           #   get_secondary, get_limits, get_ab_test, get_video_segments,
                           #   get_ad_creative, inspect_media(frame@ts), get_peer_delivery
    constraints.py         # question → typed Constraints (LLM extraction + regex fallback)
    metrics.py             # per-(ad,scope) metrics, status, meets_limit
    allocator.py           # constrained greedy optimizer (scope caps, ad limits, shared caps,
                           #   min-outcomes, indivisible/alternative reservations, budget)
    comparisons.py         # A/B analysis (pooling, isolation check) + proposed test design/feasibility
    creative.py            # segment ranking, copy/media references, new-creative briefs
    writer.py              # schema models (pydantic) → compact JSON → CSV
    llm.py                 # provider wrapper, caching, token/cost accounting, trace logging
  evaluation/
    main.py                # deterministic evaluator → evaluation.md
    reference_solver.py    # independent re-implementation for cross-checks
    evaluation.md, usage_report.md
  traces/                  # per-case JSONL agent traces (tool calls + outputs)
  prompts/                 # versioned prompt templates
  README.md, requirements.txt, .env.example
```

Flow for each case: load the request and brief → collect visible evidence through the tools (trace logged) → extract constraints from the question and limit reasons → compute metrics → allocate → analyze the A/B test, design a test, recommend creative → assemble refs → LLM writes rationale, finding and decision-rule prose from the computed facts → validate against the schema → write the row → the evaluator re-checks it.

---

## 11. Prioritized implementation roadmap [R]

| P | Milestone | Exit criterion |
|---|---|---|
| P0 | Data layer and temporal rules (`data.py`, `temporal.py`), schema models, CSV writer | Valid 500-row `output.csv` skeleton; structural checks pass |
| P1 | Deterministic metrics and allocator (rule §4.1) | 37/37 sample allocations and unallocated amounts match; all sample decision-metric values within 0.01 |
| P2 | Evaluator v1 (structure, evidence-ID existence and cutoff, recomputation, constraint checks) and the sample regression harness | `evaluation.md` produced for samples and scored set |
| P3 | Constraint extraction from question and limit reasons (shared caps, dated caps, min outcomes, reservations, contribution terms, incentives, test prices and dates) | Hand-verified answers for 1–2 cases per scored template family; evaluator WARN when there are unparsed numbers |
| P4 | Trap handling: superseding, placeholder and proxy outcomes; not-yet-effective limits; uncapped scopes; capacity; indivisible bookings; `>=` metrics | Trap-specific unit tests |
| P5 | Comparisons: A/B analysis with pooling and isolation; proposed tests with cost, budget and deadline feasibility | Matches case_01, case_32, case_636 and case_637 structure and numbers |
| P6 | Creative: segment ranking, copy-line and media references, peer benchmark comparability, new-creative briefs; frame extraction for cited timestamps | Matches case_01, case_33 and case_34 |
| P7 | LLM narrative layer with caching, token and cost accounting, and traces | Full run with `usage_report.md` |
| P8 | Full scored run, evaluator verdicts, README, packaging (`code.zip`, `chat_transcript.zip`) | SUBMISSION.md checklist passes |

**Open questions for the user:**
1. Which LLM provider, model and API key will the solution use, or should it run fully deterministic with an optional LLM?
2. May the solution add dependencies, such as an SDK, in `requirements.txt`?
3. Should frame extraction for videos and images be in scope?
