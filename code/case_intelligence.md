# Case Intelligence Report: 500 Scored Requests

Date: 2026-12-12. Branch `claude/gracious-volta-wxwujm`. Companion to `code/repository_audit.md`.
This is research only. No agent code was written and the dataset was not modified.

**Labels.** **[V]** marks a verified fact, checked by a query or by reading a file. **[H]** marks a hypothesis or interpretation that the hidden scorer has not confirmed. **[R]** marks a recommendation.

**Reproducible research scripts** live in `code/research/`. All of them open the dataset read-only, and none of them is the agent.

| File | Purpose |
|---|---|
| `casedump.py <case_id…>` | Compact evidence dump for one case: scopes, limits (with `FUTURE` flags), deliveries, outcomes and secondary reports (with `POST` flags), video segments, A/B arms, ads |
| `case_features.py` | Writes question families and evidence-trap flags for all 500 cases to `case_features.json` |
| `allocation_probe.py [sample\|scored]` | Compares the naive sample rule (v0) with v1, which adds data-level qualification and limit-history rules. Writes `allocation_probe_*.json`. v1 still reproduces **37/37** sample allocations |
| `archetypes.py` | Maps each case to the business-logic archetypes A1–A10 and writes `case_archetypes.json`, which holds the full case-ID lists behind every count in this report |

---

## 0. Key findings

1. **[V] 171 "twin" pairs.** 342 of the 500 cases come in pairs whose request rows are **byte-identical in every column except `case_id`**: same question, `as_of`, budget, limits and metric. The probe's allocation differs between the two cases of every pair (171/171). Only the database evidence differs, and the differences are exactly the traps in §2: pending versus settled reports, signed reviews after the cutoff, capacity going to zero, look-alike scopes. Consequences:
   - Any per-question or per-template caching of decisions is wrong.
   - The scorer can detect template-driven answers by comparing twins.
   - Every decision must come from that case's own evidence.
2. **[V] The sample rule is necessary but not sufficient.** Every case needs it. 144 cases also need constraints that exist **only in text or media**: shared caps, block pricing, contribution terms, worst-case bounds, creative compliance and test inventory. Another 57 cases change allocation once **limit-history rules** apply; the sample data never exercises those rules.
3. **[V] The decision space is tiny.** Each case has 1–4 eligible (ad, scope) pairs: 409 cases have 2, 72 have 3 and 18 have 4. At most 4 pairs are fundable. Discrete options per case are at most 3 blocks or bundles. No LP or MIP solver is needed (see §5).
4. **[V] Some decisions need multimodal evidence.**
   - In the Amul Nashik creative (`media/amul/nashik-scooping-parlour-1931441694681199.jpg`), a Sambhajinagar street address appears at roughly 82–88% of image height. The question's "top 76% crop" (case_638) therefore removes it, while the "must run in full" variant (case_639) keeps it. That flips the decision.
   - In case_71, ad_200 and ad_201 share one MP4. Their video segments cover different playback windows (0.4–4.4 s against 31.7–35.8 s), so only inspecting the footage in those windows shows which one satisfies "forward-facing outdoor running footage".

---

## 1. Case archetype taxonomy, classified by required logic rather than wording

Each case carries the base archetype A1 plus 0–5 others. The distribution of additional archetypes per case is: 0→80, 1→198, 2→168, 3→2, 4→42, 5→10 [V].

| ID | Archetype (business logic) | Cases | Sample coverage |
|---|---|---|---|
| A1 | Ranked, capped allocation under a secondary limit (the sample rule) | 500 (80 need nothing else) | 37/37 |
| A2 | Time-varying and shared caps: limit history, effective versus published dates, zero capacity, shared caps written in the text | 152 | 0 |
| A3 | Outcome-record qualification: which outcome record counts | 229 | 0 (samples have one report per delivery) |
| A4 | Discrete booking choice: indivisible blocks, full-budget alternatives, bundles, projected outcomes, contribution and incentives | 28 | 0 |
| A5 | Experiment interpretation: isolation, confounding, pooling, contaminated assignment, pending arms | 96 | 2 (case_01, case_32) |
| A6 | Creative compliance gate: signed creative conditions checked against copy, image or footage | 70 | 0 |
| A7 | Test design and feasibility: per-arm cost, fees, slot inventory, settle-by date | 64 | 3 (case_01, case_636, case_637) |
| A8 | Benchmark validity: past report, peer, "reference extract" | 58 | 1 (case_33) |
| A9 | Special handling of the secondary limit: `>=` floors, worst-case bounds, dual constraints, settled historical rate | 41 | 0 |
| A10 | Conditional follow-up, such as "only if settled count is zero" | 20 | 0 |

### Case IDs per archetype [V]

The complete lists are in `code/research/case_archetypes.json`. Lists of up to about 60 IDs are reproduced here.

- **A1 only (80):** case_38 49 60 90 94 111 116 117 141 147 151 169 173 175 178 179 180 183 208 211 213 214 215 218 226 231 234 243 255 270 289 295 297 299 309 316 322 340 342 351 360 361 362 372 387 395 408 417 434 447 450 453 460 461 464 466 481 484 491 497 507 510 519 521 538 542 543 547 551 553 562 577 580 590 593 602 603 608 611 624. These still carry look-alike-scope and uncapped-scope traps.
- **A4 (28):** case_36 44 54 59 63 145 158 197 245 247 282 291 293 296 307 308 343 346 440 442 470 477 518 520 532 569 586 626
- **A5 (96):** subtypes are in §1.1.
- **A6 (70):** case_52 61 64 71 75 78 86 93 101 103 126 127 132 138 157 162 171 188 192 216 228 236 237 241 242 246 249 257 267 268 276 303 304 305 326 376 379 388 391 394 397 407 409 426 433 435 451 452 454 455 456 457 459 513 516 536 570 572 579 581 588 595 599 610 612 614 625 627 638 639
- **A7 (64):** case_50 54 63 82 88 91 100 113 121 122 138 143 153 165 182 195 197 205 207 221 224 233 247 264 307 308 313 319 320 328 332 333 352 374 375 383 386 392 401 402 404 414 416 426 433 440 446 459 465 477 490 495 500 515 520 523 533 586 592 598 600 618 628 631
- **A8 (58):**
  - The reference delivery is the client's own *ineligible* scope in 40 cases: case_46 57 73 99 133 140 142 152 190 193 198 217 240 273 274 277 285 287 288 306 314 325 336 350 354 364 413 425 448 469 483 485 502 517 534 573 582 587 606 607.
  - The reference is a *peer* delivery in 17 cases: case_68 72 106 131 160 170 176 229 283 300 331 359 371 377 384 494 601.
  - case_275 is a new-creative brief that cites a peer (Ford Pro UK).
- **A9 (41):** case_54 59 63 76 85 89 128 145 189 197 200 209 222 245 247 282 291 302 307 308 343 346 349 358 380 382 389 399 429 431 437 440 470 477 518 520 561 586 626 642 643
- **A10 (20):** case_55 83 109 119 124 168 172 210 232 235 260 263 281 366 406 432 482 525 571 578
- **A2 (152)** and **A3 (229):** see `case_archetypes.json`.

### Most frequent archetype pairs [V]

| Pair | Cases | Pair | Cases |
|---|---|---|---|
| A2 + A7 | 64 | A3 + A8 | 57 |
| A2 + A3 | 52 | A2 + A6 | 46 |
| A5 + A6 | 34 | A3 + A5 | 32 |
| A3 + A6 | 32 | A3 + A9 | 30 |
| A2 + A5 | 30 | A2 + A4 | 22 |
| A4 + A9 | 20 | A10 + A3 | 20 |

All 20 A10 cases also need A3: the zero comes from a signed reconciliation that replaces a pending review.

### 1.1 Experiment subtypes inside A5 [V]

These come from the `changed_element`, `held_fixed` and `assignment_method` fields.

| Subtype | Cases | Credit rule [H, based on the problem statement and sample case_32] |
|---|---|---|
| Opening line added, nothing else | 32 (case_41 48 85 89 128 166 196 200 222 251 302 317 318 337 378 399 411 415 424 427 437 458 471 474 479 501 528 531 539 550 561 632) | Isolated. The line can be credited **if both arms are settled** at the cutoff |
| Opening line **and** CTA changed | 14 (case_77 80 112 123 134 184 244 250 294 347 393 486 503 613) | Confounded. Credit the full ad, not "the single edit" |
| Presentation changed; "verify the treatment with the catalog and playback window" | 30 (case_71 78 86 93 126 127 192 216 228 241 246 249 268 305 376 379 388 391 394 397 409 435 454 455 456 536 579 588 612 627) | Read the media and segment windows to identify what changed. Both arms share one media file and the windows differ |
| Caption line added, with incumbent, multiple elements and two treatment batches | 7 (case_58 107 355 412 449 457 565) | Pool the two treatment deliveries only if the assignment roster holds. Some arms are pending at the cutoff (case_58) |
| Contaminated assignment: refill or audience expansion outside the roster | 4 (case_52 219 541 596) | **Cannot credit.** Drop deliveries outside the assigned scope, and propose a rerun with a fixed roster |
| Language change only | 3 (case_640 642 643) | Check the copy language **and** the audience language setting (problem statement) |
| Language change plus CTA change | 1 (case_641) | Confounded |
| Language change with a pooled treatment arm | 2 (case_638 639) | Pool both treatment deliveries; spend 69.37 + 46.25 |
| Other mixtures | case_47 161 438 | Read each case |

Note on case_219 [V]: arm_02 includes delivery_541 in `scope_139`, "Open prospecting outside the assigned eligibility cohort" (ineligible). Pooling the treatment arm would credit an ineligible refill.

---

## 2. Hidden business rules

Each rule lists its source, the cases it applies to, its interpretation, the logic it requires, and what goes wrong if it is ignored.

### R1. Outcome-record qualification (A3)
- **Source:** `outcome_reports.measurement_definition` and `stage`.
- **Variants:**
  - "Signed review replacing the cumulative snapshot…" (22 cases)
  - "Final unique qualifying outcomes after reconciliation." (30)
  - "Qualification review still open" (60, count NULL)
  - "Dashboard placeholder" (20, funnel stage)
  - "Operational dashboard export … repeated household submissions" (**stage=outcome**, case_164, case_323)
  - "Planning deck labels this result as ad_X … planning attribution" (34, funnel)
  - "Migration reconciliation pending" and "Reconciled unique…" (case_58, 565)
- **Interpretation [V+H]:** the qualifying count is the latest visible record that is a signed, final or plain outcome record for `success_event`. The following never count, even when they are later or have stage=outcome: operational exports, dashboard rows, planning-deck credits and proxy funnel events.
- **Examples:**
  - case_164: the operational export of 27 (reported on `as_of`) must lose to the signed reconciliation of 23 (01-26). The signed 13 (01-30) is after the cutoff.
  - case_54: the signed review of **108** (03-18) replaces the cumulative 228.
  - case_37: the deck credits ad_97 with 154 across two deliveries, but the delivery-level outcome is 88.
- **Required logic:**
  - Filter records by stage=outcome, event = `success_event`, and `reported_on` ≤ `as_of`.
  - Exclude definitions matching the non-qualifying patterns.
  - Take the latest remaining record.
  - If it is pending (count NULL), the status is `pending`.
- **Failure if ignored:**
  - CPO computed from 228 instead of 108 inflates ad_41's efficiency 2.1×.
  - The deck credit picks the wrong creative.
  - The operational count over-credits households.

### R2. Post-cutoff evidence is invisible, including the record that would settle a pending value
- **Source:** `reported_on` in outcome and secondary reports.
- **Cases:** post-cutoff outcome records in 53 cases; post-cutoff secondary records in 11 (case_85 89 128 189 200 222 302 399 431 437 561).
- **Interpretation [V]:** this follows sample case_01. secondary-report_05 (06-08) is ignored and the ad stays `pending`.
- **Failure:** look-ahead leakage. In case_65, the post-cutoff signed review of 39 would replace 69.

### R3. Pending results that settle after the deadline cannot change today's booking
- **Source:** `settles_on` against `decision_deadline`.
- **Cases:** 41 cases with `pending_settles_after_deadline`, for example case_85: the treatment's uninstall report settles 10-22, after the 10-21 deadline.
- **Logic:** status `pending`, `meets_limit: null`, not fundable. State the settle date in the rationale and evidence refs.
- **Failure:** funding an unproven arm. That is the core penalty in sample case_01.

### R4. Limit history: published versus effective dates
- **Source:** `ad_limits.effective_on`, `reported_on`, `reason`.
- **Cases:** limit series in 152 cases; 68 published before taking effect.
- **Reason patterns:** "Provisional…", "Earlier provisional…", "Current signed…", "Next allocation window…", "Revised placement clearance after the next inventory check".
- **Interpretation [V data, H rule]:**
  - A row applies iff `reported_on` ≤ `as_of` and `effective_on` ≤ `as_of`.
  - The latest `effective_on` wins: case_91 uses $83 (04-06) over $93 (04-02) and ignores $40 (04-08).
  - A future row that is already published is for the next window only: case_82 ad-limit_492 is $125, effective 10-10, reported 10-06.
- **Impact [V]:** v0 (any reported limit) and v1 (effective history) produce different allocations in **57 cases**: case_62 82 100 143 148 165 191 195 197 205 207 221 224 247 264 290 307 313 319 320 323 328 332 333 335 367 370 375 383 385 386 392 401 402 404 416 423 436 440 462 465 473 492 495 500 514 515 520 523 533 557 576 600 618 628 629 631.

### R5. Zero operating capacity
- **Source:** `ad_limits` with `max_spend_usd = 0` and `remaining_capacity = 0`; reason "Updated operations approval … Availability is local and cannot be transferred."
- **Cases (17):** case_62 148 191 290 335 367 370 385 423 436 462 473 492 514 557 576 629.
- **Logic:** that (scope, ad) is blocked today. Unused room must **not** move to another scope ("cannot be transferred"). The next release, if published but not yet effective, is ignored.
- **Failure:** funding blocked inventory, or moving its money into a backup scope beyond that scope's own cap.

### R6. Shared caps across ads, written only in the question
- **Source:** question text, for example "The shared cap covers ad_135 and ad_136 together. The shared cap published and effective on 2026-09-29 was $133 … on 2026-10-05 is $110."
- **Cases (18):** case_82 143 165 207 221 264 332 333 375 383 386 392 401 416 495 500 515 523.
- **Logic:** an extra capacity constraint over the listed (scope, ad) pairs, using the latest dated value ≤ `as_of`.
- **Example (case_82):** ad_135 limit $72 plus ad_136 limit $53 = $125, but the shared cap is $110. So allocate $72 to ad_135 and $38 to ad_136, leaving $15 unallocated.
- **Failure:** overspending the shared cap by $15; this is invisible without parsing the text.

### R7. Uncapped eligible scopes
- **Source:** `case_scopes.max_spend_usd` NULL with `eligible = 1`.
- **Cases (73):** `eligible_uncapped` in `case_features.json`.
- **Logic [H]:** the cap comes from `ad_limits` or the text; otherwise only the budget limits it.
- **Failure:** NULL-handling crash (the first audit probe hit exactly this), or an arbitrary zero cap.

### R8. Look-alike ineligible scopes
- **Source:** `case_scopes` rows that share a region with an eligible scope but differ in age band, OS, language or audience. For example, case_58 `scope_243` is "Texas Unbooked reserve audience, excluded from this placement".
- **Cases (81):** `lookalike_ineligible`, including case_46 49 52 57 58 60 73 90 94 99 116 …
- **Logic:** decide eligibility by `scope_id`, never by city name.
- **Failure:** funding or citing ineligible evidence, the trap in sample case_02.

### R9. Minimum confirmed outcomes before funding an unproven option
- **Source:** question "Require at least N confirmed outcomes before funding an unproven option" with N between 8 and 11.
- **Cases (40):** case_43 70 74 81 87 102 114 118 129 139 149 177 225 227 238 253 254 298 311 315 327 348 390 418 421 422 487 498 522 535 545 555 559 568 597 609 619 621 634 635.
- **Finding [V]:** every *settled* candidate has ≥ N outcomes, so the threshold never binds on a settled count. It binds only on the **pending** "Qualification review still open" ad, which has 0 confirmed outcomes.
- **Twins [V]:** the 40 cases form 20 twins. In one twin the final count is visible on `as_of`; for example case_43 shows 20 outcomes for ad_41, reported 03-24 = `as_of`, so ad_41 is funded with $160. In the other it is still pending, so the proven ad is funded only up to its limit and the rest stays unallocated; for example case_139 funds ad_42 with $80 and leaves $80.
- **Failure:** funding the pending ad, or not leaving the remainder unallocated.

### R10. Indivisible blocks, full-budget alternatives and projected outcomes
- **Sources:**
  - Question text: "Book at most one complete block at its signed amount. No partial blocks. … divide its quoted budget by the historical spend … multiply by the qualifying outcomes … Round … down."
  - `ad_limits.reason`: "Signed indivisible booking … $150 total, one market and ad … No partial placement."
- **Cases:** case_54 63 197 247 307 308 440 477 520 586 (indivisible); case_59 145 245 282 291 343 346 470 518 626 (alternatives plus incentives).
- **Logic:**
  - Enumerate the blocks.
  - Projected outcomes = floor(block price × qualifying outcomes ÷ historical spend), using the R1-qualified count.
  - Check eligibility against the **settled historical secondary rate**.
  - Choose the block that best serves the objective. Unallocated = budget − block price.
- **Worked example (case_54) [V numbers]:**
  - ad_41 block $150: floor(150 × 108 ÷ 1453.08) = 11 (return rate 7.63%, passes).
  - ad_42 block $71: floor(71 × 156 ÷ 1453.08) = 7.
  - Book **ad_41 at $150**, leaving $10.
  - The greedy sample rule would instead fund ad_42 for $71 and ad_41 for $89, which is both invalid (partial block) and different.
- **Failure:** partial blocks, or using the superseded 228 count.

### R11. Contribution and incentive terms
- **Sources:**
  - Question: "signed contribution terms published and effective on 2026-12-15 are $22 per qualifying unit for ad_09 and $25 for ad_11" (case_36 44 158 296 532 569).
  - `ad_limits.reason`: "Contribution is $9.20 per qualifying order … before the per-order incentive"; also "Next-cycle finance revision: contribution $11.45 … Not approved for the current booking" (10 cases).
  - `incentive_cost_usd`: 10 cases.
- **Logic:**
  - net = projected outcomes × (contribution − incentive) − price.
  - Use only terms that are effective by `as_of` and approved for the current booking.
  - Leave the budget unallocated if neither option is positive ("Use at most one and leave the budget unallocated if neither offers positive net value").
- **Worked example (case_59) [V]:** ad_101: 21 × (9.20 − 0.55) − 135 = **$46.65**; ad_102: 29 × (6.30 − 0.55) − 135 = $31.75. Book ad_101 for $135.
- **Failure:** using next-cycle terms; ignoring the incentive; using `outcome_value_usd` (empty here).

### R12. Bundles that overlap standalone buys (knapsack)
- **Source:** question text for case_293 and case_442. Example: "Buy each option at most once. The bundle overlaps both standalone buys. … Apply the 10% secondary limit to the rollout using its combined projected uninstall and install counts."
- **Logic:**
  - Enumerate the 2³ option subsets.
  - Reject subsets that exceed the budget, the scope caps or the active ad limits.
  - Pool the projected secondary numerator and denominator for the limit check.
  - Maximize the objective.
- **Worked example (case_293) [H arithmetic]:**
  - Seattle $60 (12 orders, 3/20) plus Boston $60 (8 orders, 1/20) costs $120 for 20 orders at 4/40 = 10%, which passes (inclusive).
  - Adding the bundle to either standalone breaks the ad_13 cap of $62 or the budget.
  - Expected answer: book both standalones.
- **Failure:** greedy picks by ratio and may miss the combination.

### R13. `>=` floors, audited rates and dual constraints (A9)
- **Source:** request `secondary_operator` `>=` in 10 cases. Question text adds, for example, "The audited rate must be at least 95% … Require zero live-mode misroutes … apply separately" (case_382, case_429).
- **Logic:**
  - Inclusive comparison: case_382 ad_107 at 95/100 = 95% passes.
  - A second metric (live-mode misroute) is an additional gate taken from another `secondary_reports.metric`.
  - "Settled historical secondary rate" (20 cases) means a pending latest report cannot be used, but an earlier settled one can.
- **Failure:** strict `>` rejects an exact pass (Lovable sample: "a result exactly at the quality floor"); the second gate is missed.

### R14. Worst-case bounds that make a pending secondary fundable
- **Source:** question text for case_642 and case_643: "98 have been adjudicated and two are unresolved … each unresolved checkout can add at most one misroute … denominator stays 100 … 0 misroutes among the 98 … Require the Spanish variant's worst-case rate to be at or below the 2% limit."
- **Logic:**
  - Best case = 0/100. Worst case = 2/100 = 2%, which is ≤ 2 and passes.
  - Report the tolerance: 2 more misroutes are tolerable.
  - The option is fundable **despite** `secondary_reports` showing it as pending.
- **Failure:** the sample rule leaves the cheaper Spanish arm unfunded (CPO $4.03 against $8.05).
- **Related:** case_429 is the opposite twin, where the probe funds nothing.

### R15. Creative compliance gates (A6)
- **Sources:**
  - Question text: "Placement approval requires the shipped creative to use football-season first-app-session explainer" (20 cases).
  - `ad_limits.reason`: "The training-story slot needs the forward-facing outdoor running footage … Apply the limit to the footage that actually played in this placement" (30 trial-handoff cases); "The creative names the other market's parlour" (cap 0).
  - Media files themselves.
- **Logic:**
  - Match the required element against the ad copy, CTA, media filename and actual image or footage, using the segment `start_ms`/`end_ms` windows for what was played.
  - Non-compliant ads are ineligible today.
  - Cite the timestamp, image detail or copy line.
- **Examples [V]:**
  - case_61: ad_63 and ad_64 tie on CPO ($8.14), but only ad_64 (`football-season-app-1321092556798997.jpg`) complies. The greedy tie-break could pick the wrong one.
  - case_638 / case_639: the image address flips the decision (§0).

### R16. Benchmark validity (A8)
- **Source:** "Use delivery_X as the reference extract for this review" (57 cases).
- **What the reference is [V]:**
  - A client delivery in an **ineligible** scope (40 cases). For example, case_46's delivery_1963 reports only `outbound_click`, defined as "Paid outbound clicks. Reporting window…".
  - Or a peer delivery whose outcome is a different brand's event (17 cases), for example "New Balance campaign outcome. A campaign-linked footwear purchase…".
  - Peer measurement definitions include "Engaged sessions. The final day is a partial export" (`incomplete_day`, 20 cases).
- **Logic:**
  - Reject it as a benchmark when the goal, audience, event or window differ. Explain which breakdown matters: the eligible scope, the qualifying event, a complete window.
  - Borrow only a creative idea (peer cases ask "Suggest one idea from the peer creative and cite the detail").
- **Failure:** setting targets from clicks or sessions, or citing ineligible evidence.

### R17. Conditional follow-up (A10)
- **Source:** "Account note: Recommend a follow-up creative test for ad_46 only if the current cohort has a settled count of zero" (20 cases).
- **Logic [V]:**
  - In each twin, one case shows a signed final count of 0 visible at the cutoff. For example, case_55 ad_46: placeholder 0, then final 0 on 08-19 = `as_of`. A test is recommended, and CPO is unavailable because of the zero denominator.
  - The other twin's count is non-zero or still pending, so **no** test.
- **Failure:** proposing an unwarranted test, or dividing by zero.

### R18. Test feasibility (A7)
- **Sources:** question text such as "A useful comparison requires at least $24 of media per arm [plus a one-time $N setup fee]", and `ad_limits.reason` slot quotes (case_433: "Standard costs $28 total, needs 24 per arm, 30 available, delivers 12 per arm per day … Accelerated $22, needs 16, delivers 16/day, 17 available … start is day zero; add delivery days, then 2 review days").
- **Logic:**
  - `estimated_cost_usd` = arms × per-arm cost + fees.
  - `available_for_test_usd` = rollout `unallocated`.
  - `fits_budget` compares the two.
  - `fits_deadline` = start + ceil(needed ÷ daily rate) delivery days + review days ≤ the result date.
- **Worked example (case_433) [H arithmetic]:**
  - Standard: 2 delivery days + 2 review days → Feb 26, which is after Feb 25, so it fails.
  - Accelerated: 1 + 2 → Feb 25, which fits, and $22 ≤ $30 unallocated.
  - Choose accelerated (the largest feasible slot).
- **Example (case_91):** rollout $83 + $64 = $147, leaving $27 against 2 × $24 = $48 → `fits_budget: false`.
- **Failure:** subtracting test cost from `unallocated`, or claiming feasibility without the timing calculation.

### R19. Brief-level rules [V]
- From `campaign_briefs/*.md`: the testing allowance is up to about 50% of the total budget, and the decision deadline is relative to the cutoff.
- Qualifying-outcome definitions match `success_event` in 500/500 cases. No brief rule contradicts request fields. The brief mainly supplies the narrative goal and the definitions to cite.

---

## 3. Adversarial test matrix [R]

Build these as unit and regression tests on top of real cases. Expected behaviour comes from the rules above; "probe" means `allocation_probe.py` v1.

| # | Scenario | Real case | Expected behaviour | Rule |
|---|---|---|---|---|
| T01 | Conflicting counts: operational export newer than signed | case_164 / 323 | Use signed 23, not 27; cite both and explain | R1 |
| T02 | Planning-deck credit against delivery-level results | case_37 | ad_98 wins in both scopes (CPO $6.79 and $20.19); deck's 154 ignored | R1 |
| T03 | Superseding signed review before the cutoff | case_54 | 108 replaces 228 | R1 |
| T04 | Superseding signed review after the cutoff | case_65 | Keep 69; ignore 39 (04-10) | R2 |
| T05 | Pending secondary settling after the deadline | case_85 | Treatment not fundable; fund control $130 | R3 |
| T06 | Pending outcome against min-outcome rule (twin pair) | case_43 vs case_139 | $160 to ad_41 against $80 to ad_42 plus $80 unallocated | R9 |
| T07 | Zero settled count gates a follow-up (twins) | case_55 and its twin | Test recommended only where the final count is 0; CPO `unavailable` | R17 |
| T08 | Future-dated limit published before the cutoff | case_82, case_91 | Ignore $125 (10-10) and $40 (04-08) | R4 |
| T09 | Capacity drops to zero, not transferable | case_62, case_148 | NE blocked; fund only the backup scope's own limit ($62 / $60) | R5 |
| T10 | Shared cap below the sum of ad limits | case_82 | $72 + $38 = $110; $15 unallocated | R6 |
| T11 | Uncapped eligible scope | case_38 | No crash; capped by budget, limits and text | R7 |
| T12 | Look-alike ineligible scope with stronger numbers | case_02 (sample), case_58 | Never fund or benchmark; explain | R8 |
| T13 | Indivisible blocks against greedy | case_54 | One $150 block; $10 unallocated | R10 |
| T14 | Contribution minus incentive, alternatives | case_59 | ad_101 $135 (net $46.65) | R11 |
| T15 | Next-cycle terms visible but not approved | case_59 (ad-limit_738) | Ignore $11.45 terms | R11, R4 |
| T16 | Bundle knapsack with pooled secondary | case_293 | Two standalones; pooled 10% passes (inclusive) | R12 |
| T17 | Exactly at a `>=` floor | case_382 | 95% passes; second gate (0 misroutes) also checked | R13 |
| T18 | Worst-case bound on a pending secondary | case_642 / 643 | Spanish arm funded; best 0%, worst 2%, tolerance 2 | R14 |
| T19 | Same CPO, only one creative compliant | case_61 | ad_64 funded; tie-break must not decide | R15 |
| T20 | Image detail decides eligibility | case_638 / 639 | Crop: fundable. Full image: not fundable, $0 | R15 |
| T21 | Shared media, different played windows | case_71 | Inspect 0.4–4.4 s against 31.7–35.8 s; fund the matching one | R15 |
| T22 | Confounded A/B (line plus CTA) | case_77 | Credit the full ad, not "the single edit" | §1.1 |
| T23 | Contaminated assignment and pooled arm | case_219 | Do not pool delivery_541; propose rerun with fixed roster | §1.1 |
| T24 | Pooled treatment arm (2 deliveries) | case_638 | Pool spend 115.62 and outcomes 27 | §1.1 |
| T25 | Language claim needs copy **and** audience language | case_640 / 641 | 641 confounded by CTA change | §1.1 |
| T26 | Reference extract with clicks only | case_46 | Reject benchmark; outbound clicks ≠ qualifying outcome | R16 |
| T27 | Reference extract with a partial-day session export | case_99 | Reject as benchmark; explain the incomplete window | R16 |
| T27b | Peer benchmark with a different brand outcome | case_68 | Reject as target; borrow one cited creative idea only | R16 |
| T28 | Test cost exceeds the balance | case_91 | `fits_budget: false`; `unallocated` unchanged | R18 |
| T29 | Slot timing feasibility | case_433 | Accelerated slot; settles Feb 25 | R18 |
| T30 | Budget 0 | case_34 (sample) | `[]`, unallocated 0, creative and test only | A1 |
| T31 | All options blocked or failing | case_429, case_639 | Empty allocation, full unallocated, explicit reason | A1 |
| T32 | Twin consistency | all 171 pairs | Outputs must differ where evidence differs; the same template must not produce the same answer | §0 |
| T33 | Creative claim without evidence | any A6/A5 | The evaluator rejects a recommendation without a `source_id` that exists and is visible at `as_of` | — |
| T34 | Multiple ads in one scope after a limit | case_16 / 26 (samples) | Next-best fills the remaining room | A1 |

---

## 4. High-risk failure scenarios (ranked by impact × frequency)

1. **Template caching or LLM pattern-matching on question text:** 342 twin cases. One systematic error flips half of each pair.
2. **Wrong outcome record** (operational export, deck credit, superseded or post-cutoff): 229 A3 cases.
3. **Limit history misread** (future rows applied, provisional rows used): 57 allocations change; 152 cases are exposed.
4. **Text-only constraints not parsed** (shared caps, blocks, contribution, worst-case, floors): 144 cases where the sample rule is insufficient.
5. **Creative gates decided without looking at media:** 70 A6 cases. Some of them (case_638/639, case_71, case_61) are impossible to get right from metadata.
6. **Over-claiming A/B credit:** 96 A5 cases; confounded or contaminated in at least 22.
7. **Pending or zero handling:** 54 "low-evidence" cases (pending outcome or secondary, zero outcomes, or no fundable option). Division by zero and funding unproven ads are the typical bugs. List: case_55 58 83 85 87 89 109 118 119 124 128 129 139 168 172 189 200 210 222 225 227 232 235 254 260 263 281 298 302 311 327 366 390 399 406 429 432 437 482 487 498 522 525 545 555 559 561 571 578 597 609 619 642 643.
8. **Feasibility arithmetic errors** (test cost, timing): 64 A7 cases.

---

## 5. Decision-space analysis: which optimization method

**Facts [V]:**
- At most 4 eligible (ad, scope) pairs per case; at most 4 fundable.
- Discrete options: at most 3 (blocks or bundles).
- Continuous constraints are budget, scope cap, ad limit and shared cap.
- The objective is linear per dollar: CPO, outcomes per dollar, or net per dollar.

**When greedy is provably correct:**
- Fractional allocation with a constant rate per pair, and capacity constraints that form a **laminar family** (nested or disjoint sets: pair limit ⊂ scope ⊂ budget).
- This is a fractional knapsack with nested caps, where best-rate-first is optimal.
- It covers every sample case and the A1/A2/A3 cases without shared caps.
- The generator of the samples itself behaves greedily: 37/37 matched.

**When greedy can be wrong:**
1. **Indivisible or alternative blocks (R10, R11):** 0/1 choice. Greedy splits blocks; this is invalid.
2. **Overlapping bundles (R12):** subset selection with combined secondary pooling.
3. **Shared caps that cross scope boundaries (R6):** the constraint family is no longer laminar when a scope holds another ad besides the shared ones. Greedy can then starve a better use of a scope. [H] It is rare here, because the 18 shared-cap cases have one ad per scope.
4. **Pooled secondary across the plan** (case_293: "Apply the 10% secondary limit to the rollout using its combined projected counts"): the constraint is non-separable.
5. **Ties** (case_61): greedy order is arbitrary. Resolve with compliance gates first, then a deterministic tie-break.

**Recommendation [R]: a hybrid deterministic decision engine. No LP or MIP library.**
- **Gating first:** eligibility, compliance, the qualified-evidence status, and secondary pass, including worst-case, floor and dual gates.
- **Continuous part:** greedy by objective rate under budget, scope, limit and shared caps, which reproduces the samples. Then a **brute-force verifier**: with at most 4 pairs, enumerate allocation orders and boundary points, or solve the 4-variable LP in closed form by checking vertices. Flag any case where greedy is beaten, and keep greedy's answer only when it equals the optimum.
- **Discrete part:** exhaustive enumeration of option subsets (≤ 2³), checked against all constraints and scored by the objective.
- **Justification:** enumeration is exact, explainable and cheap here. An LP or MIP framework adds a dependency without changing any answer [H, to be confirmed by the verifier on the full run].

---

## 6. Competitive opportunities beyond the samples

1. **Rule engine keyed to evidence, not text:** apply R1–R18 uniformly. The 171 twin pairs then turn into a built-in consistency test: identical questions must diverge exactly where the evidence diverges.
2. **Provenance ledger:** every number in the output carries its `source_id`s, `reported_on`, visibility flag and the rule that selected it. `evidence_refs_json` is then generated from the ledger, so no ref can be invisible, unused or fabricated.
3. **Independent recomputation:** the evaluator recomputes metrics and allocations from raw tables with separate code, the reference solver plus the brute-force optimum, and diffs them against the agent's output.
4. **Constraint-conflict detector:** flag when text and data disagree; for example the question's shared cap against the sum of `ad_limits`, or contribution terms that are not effective. Record the resolution in the rationale.
5. **Counterfactual explanations:** for each rejected option, state the smallest change that would flip it: "ad_12 would win if its pending uninstall rate settles ≤ 10% by 06-07"; "Spanish arm tolerates 2 more misroutes". This answers the "what would change the plan" requirement directly.
6. **Evidence sufficiency score** per decision: settled, pending, worst-case-bounded, zero or confounded. This drives status fields, `meets_limit: null`, and whether to propose a test instead of spending.
7. **Campaign-level caching:** 30 campaigns and 221 ads. Cache brief parsing, ad catalog data and media descriptions (frames at the segment windows, image OCR or vision captions) per campaign and media file. 28 MP4 and 60 JPEG files are processed once, not per case. Never cache per question (see §0).
8. **Deterministic question parser first, LLM second:** the frequent constraint sentences are fixed templates (§7 lists them). Use regex extraction for them, and LLM extraction with schema validation only for the long tail. This saves tokens and removes nondeterminism.

---

## 7. Fixed constraint sentences found in the questions [V]

| Count | Sentence (normalized) | Maps to |
|---|---|---|
| 57 | "Use delivery_X as the reference extract for this review." | R16 |
| 40 | "Require at least N confirmed outcomes before funding an unproven option." | R9 |
| 34 | "Account note: Use the available room in each approved market where the delivery-level results support it." | R1 / A1 |
| 30 | "Keep the currently approved cue, audience, placement, offer, destination, and CTA fixed wherever they are not the single proposed change." | A5 / A7 `held_fixed` |
| 20 | "Account note: Recommend a follow-up creative test for ad_X only if the current cohort has a settled count of zero." | R17 |
| 20 | "Use the settled historical secondary rate to check eligibility." | R13 |
| 18 ×3 | "The shared cap covers ad_X and ad_X together." / "…published and effective on DATE was $N." / "…is $N." | R6 |
| 10 | "Book at most one complete block at its signed amount." / "No partial blocks." / "Round the projected count down…" | R10 |
| 10 | "The reservations are full-budget alternatives." / "Use at most one and leave the budget unallocated if neither offers positive net value." | R11 |
| 10 | "The audited rate must be at least N." | R13 |
| 8 / 6 | "A useful comparison requires at least $N of media per arm [plus a one-time $N setup fee]." | R18 |
| 6 | "The signed contribution terms published and effective on DATE are $N per qualifying unit for ad_X and $N for ad_X." | R11 |
| 2 | "Buy each option at most once." / "The bundle overlaps both standalone buys." | R12 |
| 2 | "Require the Spanish variant's worst-case rate to be at or below the N limit before spending today." | R14 |

`question_dates_after_asof` = 0 [V]. Every date cited in a question is ≤ `as_of`, so dated terms in the text are currently effective unless they are superseded.

---

## 8. Implementation priorities (revised from the audit roadmap)

| P | Work | Why first | Gate |
|---|---|---|---|
| P0 | Data layer, visibility (R2), outcome qualification (R1), limit history (R4/R5), NULL caps (R7) | Affects 229 + 152 cases; pure data | v1 probe parity: 37/37 samples |
| P1 | Base allocator with gating and greedy; brute-force verifier; ties | Every case | 0 greedy-against-optimum disagreements, or each one explained |
| P2 | Deterministic question parser for §7 templates (R6, R9, R10, R11, R13, R14, R17, R18) | 144 cases need text constraints | 100% of template sentences parsed in the 500 cases; unparsed numbers or dates flagged |
| P3 | Discrete enumerator (blocks, alternatives, bundles) | 28 cases; greedy is invalid there | case_54, 59 and 293 hand-checked |
| P4 | A/B analyzer: isolation classes (§1.1), pooling, contamination, pending arms | 96 cases | Subtype table reproduced automatically |
| P5 | Evaluator v1: structure, provenance, recomputation, constraints, twin-consistency, adversarial suite T01–T34 | Guards everything after | All T-tests pass |
| P6 | Media pipeline: frame extraction at segment windows (ffmpeg), image inspection, cached per media file; compliance matcher (R15) | 70 cases; some impossible without it | case_61, 71, 638 and 639 correct |
| P7 | Feasibility calculator (R18) and test designer | 64 cases | case_91 and 433 hand-checked |
| P8 | Benchmark validator (R16) and creative briefs | 58 cases | Rejection reasons cite the measurement definition |
| P9 | LLM narrative layer (rationale, findings, decision rules) from the provenance ledger; usage accounting | Quality, not correctness | Token and cost report |

**Open questions for engineering review:**
1. Interpretation of R7 (uncapped scope means budget-limited) and R12 (bundle arithmetic). Confirm before coding.
2. Media inspection needs a vision-capable model or manual-free heuristics (OCR is unavailable, since `tesseract` is not installed). Decide on the provider.
3. The rules [H] in R6, R10–R14 and R18 are reconstructions from text and have no worked sample. Hand-verify one case per rule before relying on it.
