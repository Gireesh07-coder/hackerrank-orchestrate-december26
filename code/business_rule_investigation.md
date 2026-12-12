# Business-rule investigation: six open P0 assumptions

Scope: the six assumptions left open after P0 (commit `efd0d49`). No P0 code was changed.
Every figure below is reproduced by `python3 code/research/rule_probes.py`, which only reads the dataset.

Legend: **[C] confirmed** = stated in the challenge documentation, or shown by a worked example in `sample_output.csv`.
**[S] supported** = not stated anywhere, but the data, the question wording and the alternatives all point one way.
**[U] unresolved** = the evidence does not decide it.

Sources inspected: `problem_statement.md`, `dataset/output_json.md`, all 30 briefs, all 537 request questions, `sample_output.csv` (37 worked plans), and the 8 SQLite tables.

## Summary

| # | Assumption | Verdict | Change to P0? | Cases affected |
|---|---|---|---|---|
| 1 | NULL scope cap on an eligible scope means "no scope-level cap" | **[S]** | No | 80 scopes in 73 scored cases; 0 samples |
| 2 | Pending past its `settles_on` stays pending (not fundable) | **[U], but moot** | No | 0 occurrences |
| 3 | When the latest visible report is pending, do not fall back to an older settled one | **[C]** for the output format; **[C]** for case_189 by its own question text | No | 1 occurrence (case_189) |
| 4 | Peer deliveries are visible when `delivery_date` ≤ `as_of`; their reports by `reported_on` | **[S]** | No | 14 deliveries in 4 sample cases |
| 5 | Hide a comparison if any of its rows is reported after `as_of` | **[C]** that the cutoff applies; the per-row case is **moot** | No | 0 comparisons hidden |
| 6 | `remaining_capacity` is not a dollar amount | **[C]** not dollars; unit **[U] but moot** | No | 18 rows (17 zero, 1 non-binding) |

**Recommendation: no P0 change is supported by the evidence.** Two small additions (Q2 and Q6) are defensive only and can wait for your call.

---

## 1. Uncapped scopes

**What P0 does:** `ScopeEvidence.cap_usd = None` means the scope has no scope-level cap. Spend is then bounded only by any active ad limit and the request budget.

**Documentation.** `problem_statement.md` describes `case_scopes.sqlite` as: "Client scopes carry eligibility and spend limits." Nothing says what a missing limit means. No brief mentions scope caps (0 of 30 use the words cap, ceiling or limit for spend).

**Data.**
- 646 eligible scopes have a cap; **80 eligible scopes have NULL**, spread over 73 scored cases. **No sample case has one**, so there is no worked example.
- 468 of 468 ineligible scopes have NULL. For those, NULL clearly means "not applicable", not "zero".
- Of the 80 uncapped scopes:
  - 36 have an active ad limit for every delivered ad.
  - 26 have limits for some ads.
  - 18 have no ad limit at all, so the request budget is the only bound.
- There are no eligible scopes with cap = 0 among the uncapped ones. "Blocked" is expressed by an explicit 0, never by NULL: 29 eligible scopes have cap 0.

**Question wording.**
- case_38 (scope_329 uncapped, no ad limit, the only eligible scope) asks: "Which creative earns the next $145…". If NULL meant "no money may go here", the question would have no possible answer. The same template appears in case_179, case_231, case_360, case_408, case_453 and others.
- case_63 (scope_345 uncapped) is bounded by signed block quotes in `ad_limits` ($131 and $62), which the question tells you to use ("Book at most one complete block at its signed amount").

**Twin pairs.** 34 twin pairs touch an uncapped eligible scope. In 24 both twins share the same uncapped pattern. In the other 10, the difference is a different trap: for example, case_462 has scope_938 with cap $10 and ad_09 blocked at $0, while its twin case_115 has scope_704 uncapped with a $125 ad limit. NULL is never paired against an explicit cap that the question tells you to honour.

**Verdict [S].** NULL on an eligible scope means "no scope-level cap". The other readings ("zero", "unknown, so don't spend") would leave 18 scopes with no fundable room at all, and contradict "earns the next $X" questions. This is **not confirmed** by a worked example.

**Remaining risk.** If the hidden grader expects NULL to mean "unknown, so allocate nothing", 73 cases would differ. There is no evidence for that reading.

## 2. Overdue pending counts

**What P0 does:** if a pending report's `settles_on` is on or before `as_of` and no settled report is visible, it is marked `pending_overdue_no_settled_report`. It stays PENDING and is never treated as zero.

**Documentation.** `output_json.md`: "`pending` means the result is still expected"; "`unavailable` means there's no usable value at the cutoff, for example when a report is missing…". An overdue result could reasonably be called either.

**Data.** Across every delivery any case can see (eligible, ineligible and peer), **0 resolutions are overdue**. In this dataset every pending report has `settles_on` > `as_of`.

**Verdict [U], but moot.** The documentation does not settle PENDING versus UNAVAILABLE for an overdue result, and no case exercises it. Both statuses are non-fundable with `value: null`, so the allocation would be the same either way.

**No change.** Optionally, P1 could map the reason to `unavailable` in the output; it changes no allocation in this data.

## 3. Older settled values when the latest report is pending

**What P0 does:** the latest visible report wins even when it is pending. An older settled report is recorded as `latest_settled_id` and `latest_settled_rate_pct` for diagnostics only, and is never used as the value.

**Documentation.** `output_json.md`: a result is `confirmed` when it "has settled by the cutoff" and `pending` when it "is still expected"; `meets_limit` is `null` "if the evidence can't establish either".

**Worked examples [C].** `sample_output.csv` has **64 pending secondary metrics; all 64 report `value: null` and `meets_limit: null`.** None carries a value forward. For example, case_01 ad_12 in scope_29 reports "pending", null, null.

**Data.** Only **one** eligible delivery has a pending latest report with an older settled one behind it: case_189, delivery_947.
- secondary-report_2518 is settled, 85/98, reported 2026-11-09.
- secondary-report_2517 is pending, denominator 98, reported 2026-11-12, settles 2026-11-18.
- secondary-report_2519 is settled, 85/98, reported 2026-11-18, which is after the `as_of` of 2026-11-13, so it is hidden.

Note: the report IDs are out of date order. P0 orders by `reported_on`, not by ID.

**Question wording [C for this case].** case_189: "Use its latest published snapshot even if reconciliation is pending… If the latest audit is pending, defer that ad and use the settled eligible alternative if available." That is exactly P0's behaviour.

**Possible confusion, checked.** 20 scored cases say "Use the settled historical secondary rate to check eligibility" (case_54, case_59, case_63, case_145, …). All 40 of their eligible secondaries are simply CONFIRMED. The phrase contrasts the measured historical rate with the projected block outcomes in the same question, not "fall back past a pending report".

**Verdict [C].** Do not use an older settled value. No change.

## 4. Peer delivery visibility

**What P0 does:** a peer delivery is included only when its `delivery_date` ≤ `as_of`. Its outcome and secondary reports then go through the normal `reported_on` ≤ `as_of` cutoff.

**Documentation.** "Base today's allocation on the evidence available by `as_of`." Peers: "Use supplied peer performance as a benchmark only when the goal, audience, and measurement window are comparable."

**Data.**
- 14 peer deliveries are dated after their case's `as_of`, all in sample cases 18, 24, 32 and 35.
- **None of them is cited anywhere in those cases' worked plans.** Those plans cite only client deliveries, reports, limits and comparisons.
- 74 report rows on visible peer deliveries are dated after the cutoff and are already hidden by the report-level rule.
- The one worked plan that uses a peer (case_33) cites ad_91 and delivery_736 (dated 2026-11-12, before the `as_of` of 2026-11-18). It refuses the peer as a benchmark: "The peer ran in a different flight with a different offer."

**Verdict [S].** Consistent with the documentation and every worked example. It is not directly confirmed, because no sample needed a post-cutoff peer delivery. The report-level cutoff for peer reports is **[C]** by the general `as_of` rule.

**Note for P1/P2.** 660 of 812 visible peer-delivery outcome resolutions are UNAVAILABLE because the peer reports a different success event. That matches the documentation's "only when comparable" rule and should stay that way: no peer benchmark across different events.

## 5. A/B test evidence cutoff

**What P0 does:** a comparison is visible only if all of its `ab_tests` rows have `reported_on` ≤ `as_of`. Arm results come from each arm delivery's own reports, each under the normal cutoff.

**Documentation [C].** "Base today's allocation on the evidence available by `as_of`." For completed tests: report "which results are pending" (`output_json.md`, comparisons_json). So a visible test may have pending arm results.

**Data.**
- 98 comparisons. **0 have rows with different `reported_on` dates**, so "any row late" and "all rows late" are the same thing.
- **0 comparisons are hidden in any case**: every comparison linked to a case is reported by its `as_of`.
- **11 arm deliveries** have their own outcome or secondary reports after the cutoff (for example case_58 ab-test_58 delivery_698/699, case_85 ab-test_85 delivery_655, case_89, case_128, case_200). P0 already hides those reports and resolves the arm at `as_of`. case_85's arm_02 secondary is PENDING and settles after the deadline, which is exactly the "which results are pending" situation the contract describes.

**Verdict.** The cutoff is **[C]**. The strict whole-comparison rule is **moot** here. The real A/B timing issue (late arm results) is already handled per report. No change.

## 6. `remaining_capacity` units

**What P0 does:** `remaining_capacity` is kept as-is. A value of 0 (or `max_spend_usd` = 0) marks the limit as blocked. It is never converted into dollars.

**Documentation.** `ad_limits.sqlite` is "Ad-specific spend **or fulfillment** limits". This suggests capacity is a fulfillment (unit) count, but does not say so.

**Data.**
- 792 limit rows; only **18** have a `remaining_capacity`.
- **17 are 0, and all 17 also have `max_spend_usd` = 0.** Their reasons read "Updated operations approval for … stock / slots / appointments … Availability is local and cannot be transferred." The block is the same whatever the unit.
- **1 is non-zero:** ad-limit_01 (case_01, scope_110, ad_12), with `max_spend_usd` 55, `remaining_capacity` 12, reason "Boston operations cleared up to $55 of additional spend…".

**Worked example [C].** case_01's plan allocates **$55** to ad_12 in scope_110 and cites "ad-limit_01: Boston text is capped at $55". If capacity were dollars, the allocation could not exceed $12. **So capacity is not a dollar cap.** As units: ad_12 there has 8 outcomes on $72 (CPO $9), so $55 buys about 6 outcomes, below 12. The capacity does not bind, which is consistent with the example.

**Verdict.** "Not dollars" is **[C]**. "Fulfillment units" is **[S]**: it fits the documentation and the one example. Whether a non-zero unit capacity should ever turn into a spend bound (units × CPO) is **[U] and moot**: it never binds in this dataset.

**No change.** Optionally, P1 could assert that a non-zero capacity never binds, as a safety check.

---

## What would change these verdicts

- A newer dataset or a grader note that defines NULL scope caps (Q1).
- Any case where a pending report is past its `settles_on` at `as_of` (Q2).
- A non-zero `remaining_capacity` that is smaller than `max_spend_usd` / CPO (Q6).
- A comparison whose rows carry different dates (Q5).

`rule_probes.py` reports all four conditions, so rerunning it on new data flags any of them.
