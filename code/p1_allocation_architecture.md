# P1 Allocation Architecture

Status: design only. No P1 code exists. P0 is unchanged.

Branch: `claude/gracious-volta-wxwujm`. Local HEAD is `ab76461`. The remote is at `efd0d49`; `ab76461` is **not pushed** (1 ahead).

**Labels.**
- **[F] fact:** checked against the repository by a query, a test or a file read in this session.
- **[A] assumption:** a design choice not confirmed by the documentation or a worked example.
- **[Q] open question:** needs your decision or more evidence.

**Inputs read for this report:** AGENTS.md, problem_statement.md, SUBMISSION.md, dataset/output_json.md, code/repository_audit.md, code/case_intelligence.md, code/business_rule_investigation.md, all P0 modules and tests, and the research scripts.

**New checks run for this report** (throwaway, in the session scratchpad, not committed):
- A parity run of the sample rule on top of P0 evidence.
- A metric-formula check against `sample_output.csv`.
- A shared-cap structure check.

---

## 0. Pre-implementation verification

### 0.1 Repository state [F]
- **Commits.** `bf718ed` (audit), `0d742df` (research), `efd0d49` (P0), `ab76461` (rule investigation). All are present locally. `ab76461` awaits push approval.
- **Tests.** P0 has 55 passing tests (37 synthetic, 18 real-data). The full-dataset check gives 0 integrity issues and 0 invariant violations.
- **Empty files.** `code/main.py` and `code/evaluation/*` are still 0 bytes.

### 0.2 Is P0 a sound foundation? [F]
- **P0 evidence plus the plain sample rule reproduces 37/37 worked allocations exactly.**
- P0 evidence plus the plain sample rule matches the research probe (`allocation_probe.py` v1) in **532/537** cases.
- The 5 differences are case_59, case_145, case_245, case_518 and case_626. All are `net_value` requests with an empty `outcome_value_usd`, where the plain rule is undefined; the two codes break the resulting tie differently. They need text and limit-reason contribution terms (§6.3), so they are not P0 defects.

### 0.3 Discrepancies between documents and code

| # | Where | Discrepancy | Resolution |
|---|---|---|---|
| D1 | case_intelligence.md R13 | Says "settled historical secondary rate" means "an earlier settled [report] can" be used. | **Superseded** by business_rule_investigation.md §3. All 20 such cases are plain CONFIRMED, and case_189's text says to defer on a pending latest audit. P1 follows the investigation: no fallback. |
| D2 | case_intelligence.md §0.3 / §5 | "Each case has 1–4 eligible (ad, scope) pairs." | True for the **500 scored** cases. Sample cases 02–31 have **8 or 10** pairs. The verifier must scale to 10 (§12.3). |
| D3 | P0 versus the output contract | P0 resolves evidence **per delivery**. Allocation and `decision_metrics_json` are **per (ad, scope)**. 10 scored (ad, scope) pairs have 2 deliveries. | P1 adds an aggregation layer (§2.2). This is a gap, not a P0 bug. |
| D4 | allocation_probe.py versus P0 | The probe's non-qualifying regex also drops "Qualification review still open" and "Migration reconciliation pending" rows that have a count. | There are no such rows: all 62 have a NULL count, so both treat them as pending. No effect. |
| D5 | Probe versus contract | The probe ranks `net_value` per dollar. The worked examples report `net_value` as a **total**: outcomes × value − spend (16/16 match). | Rank per dollar, report the total (§6). Both are consistent. |
| D6 | case_intelligence §5 | "Greedy is exact when caps are laminar." The shared-cap structure was only a hypothesis there. | **Now verified:** in all 18 shared-cap cases the two shared ads sit in different scopes, and no other ad shares those scopes. The constraint family stays laminar, so greedy remains exact (§3.2). |

None of these blocks P1. D1 and D3 change the design and are reflected below.

---

## 1. Formal problem definition

For one request *r*, the inputs are:
- the P0 `CaseEvidence` for *r*, which is already cut off at `as_of`;
- the request fields: objective, success event, value and incentive, secondary metric, operator and limit, budget *B*, and deadline;
- in P2, constraints parsed from the question text.

Find allocations *x_p* ≥ 0 (USD) over candidate pairs *p* = (ad, scope) that:

1. **satisfy every hard constraint:** eligibility, gates, budget, scope caps, ad limits, shared caps, and the discrete booking rules;
2. **optimize the client's objective,** measured only on qualified, visible evidence;
3. **leave** *U = B − Σ x_p* **unallocated, and explain it;**
4. **record why** each candidate was funded or rejected.

Hard constraints dominate the objective. A plan that spends less but is compliant always beats one that spends more but violates a constraint (problem statement: "Leave unsupported spending unallocated").

---

## 2. Mathematical optimization model

### 2.1 Sets and data
- *S* = the case's scopes with `eligible = 1` [F: P0 `eligible_scopes()`].
- *P* = {(a, s) : s ∈ S, ad *a* has at least one delivery in *s* with `delivery_date` ≤ `as_of`} [F: P0 `ScopeEvidence.deliveries`].

### 2.2 Per-pair evidence: aggregation over deliveries (new in P1)
For *p* = (a, s) with visible deliveries *D_p*:
- spend *c_p* = Σ spend, and outcomes *q_p* = Σ count, **only if every** *d* ∈ *D_p* has a CONFIRMED outcome.
- The secondary rate is *ρ_p* = Σ num ÷ Σ den, **only if every** secondary is CONFIRMED and Σ den > 0.
- If any delivery is PENDING, the pair is PENDING. If any is UNAVAILABLE and none pending, the pair is UNAVAILABLE.

Evidence:
- [F] This is what the research probe does, and it reproduces 37/37.
- [A] Pooling two deliveries of the same ad in the same scope is right for the allocation metric. The contract says "report the combined result when the evidence supports pooling" in the A/B context.

**[Q1]** Should a pair whose two deliveries are separate A/B arms (for example case_58's treatment batches) be pooled for allocation, or only for the comparison? Affects 10 scored pairs.

### 2.3 Gates
*g_p* ∈ {pass, fail(reason)} is decided **before** optimization; see §5 for the order. Then *x_p* = 0 for every failing *p*.

### 2.4 Continuous model (every case without a discrete booking)

```
maximize    Σ_p  w_p · x_p
subject to  Σ_p x_p              ≤ B                    (budget)
            Σ_{p ∈ s} x_p        ≤ C_s    ∀ s with a cap (scope cap; NULL = no constraint)
            x_p                  ≤ L_p    ∀ p with an active ad limit (0 if blocked)
            Σ_{p ∈ H_k} x_p      ≤ h_k    ∀ shared cap k (from text, P2)
            x_p = 0                       ∀ p with a failing gate
            x_p ≥ 0
```

The rate *w_p* depends on the objective (§6). Pairs with *w_p* ≤ 0 are never funded: the optimum gives them zero.

### 2.5 Discrete extension (blocks, alternatives, bundles: 28 scored cases, P3)
- Options *o* have a fixed price *π_o*, a projected outcome count *Q_o* and a projected secondary.
- Choose *y_o* ∈ {0, 1}, with Σ_{o ∈ A} *y_o* ≤ 1 for each mutually exclusive group *A*.
- Then Σ *π_o y_o* ≤ *B* plus the same caps, maximizing Σ *value_o y_o*.
- [F] At most 3 options per case, so there are ≤ 2³ = 8 subsets.
- A pooled secondary over the chosen set (case_293) is checked per subset. It is non-linear, but trivial when enumerated.

### 2.6 Is this a linear program? [F/A]
The base problem (§2.4) is an LP. Its constraint matrix is a **laminar packing system**: each pair sits in a chain ad-limit ⊂ scope ⊂ budget, and shared caps are disjoint from the scope chains (D6). For such systems, **greedy by rate is optimal**: it is a fractional knapsack with nested capacities.

What makes the full problem *not* a pure LP:
- the 0/1 blocks and alternatives (§2.5);
- pooled secondary limits over a chosen set;
- **conditional rules from the text** ("only if the settled count is zero", "require at least N confirmed outcomes before funding an unproven option", "if the latest audit is pending, defer that ad and use the settled alternative").

The conditional rules are **gates**, decided before optimization, not constraints inside it. Once they are applied, the remainder is either an LP with laminar structure or a tiny enumeration.

---

## 3. Algorithm comparison

| | A. Greedy (constrained) | B. Dynamic programming | C. LP (simplex or library) | D. MILP | E. Hybrid: gates, then greedy, then enumeration |
|---|---|---|---|---|---|
| **Formulation** | Sort pairs by *w_p*; give each min(remaining budget, scope room, ad limit, shared room). | Knapsack over integer dollars (B ≤ 200) and options. | §2.4 as stated. | §2.4 plus §2.5 with binary *y*. | Gates (§5), then greedy for the continuous part and exhaustive enumeration for discrete options; an independent exact check (§12). |
| **Represents** | Budget, nested caps, ad limits, disjoint shared caps. | Everything discrete; continuous only on a dollar grid. | All linear caps, including overlapping shared caps. | Everything, including blocks and alternatives. | Everything in this dataset. Conditionals as gates; discrete by enumeration. |
| **Complexity** | O(n log n), n ≤ 10. | O(B · n) ≈ 2,000 states. | Polynomial; trivial at n ≤ 10. | Exponential in theory; trivial at ≤ 3 binaries. | Greedy O(n log n) plus ≤ 8 subsets × greedy. |
| **Implementation** | ~40 lines, stdlib. | ~100 lines; rounding issues. | Needs scipy or PuLP, or a hand-written simplex. | Needs a MILP solver (PuLP/CBC, OR-Tools): a new dependency. | ~200 lines, stdlib. |
| **Accuracy here** | Exact on 37/37 samples and on laminar caps [F]. Wrong on blocks (case_54: splits a $150 block) [F]. | Exact on a $1 grid; allocations are whole dollars anyway [F]. | Exact for the continuous part; no blocks. | Exact. | Exact on every structure seen [F/A]. |
| **Failure modes** | Discrete options; non-laminar shared caps; ties decided arbitrarily. | Grid errors if limits weren't whole dollars (they all are [F]); harder to explain. | Degenerate ties give solver-dependent vertices (nondeterministic choice among equal optima); a dependency. | Same tie problem; solver versions; opaque explanations. | Needs a gate for every rule. A missed rule shows up as a verifier disagreement or a test failure, not silently. |
| **Justified?** | As the core, yes. Alone, no. | No: adds nothing over enumeration at this size. | No: the same answers as greedy on laminar data, plus a dependency. | No: the discrete space is ≤ 8 subsets. | **Yes (selected).** |

### 3.1 Selected algorithm: hybrid deterministic optimization (E)

**Evidence.**
- Scored cases have ≤ 4 pairs and ≤ 3 discrete options [F].
- All money bounds are whole dollars: 0 fractional budgets, scope caps, ad limits or secondary limits [F].
- Shared caps keep the structure laminar (D6) [F].
- Greedy reproduces 37/37 worked allocations [F].

**Business justification.** Every step maps to a sentence a marketer can read: "ranked by cost per qualifying outcome", "capped at the $55 ad limit", "the $150 block wins on projected outcomes". This is what `rationale` and `evidence_refs_json` need.

**Trade-off.** We give up generality, such as overlapping shared caps, which a generic LP would handle. That gap is covered by the verifier (§12): if a future case breaks laminarity, the exact check reports a disagreement instead of a silently wrong answer.

**Effect on correctness.** Results are exact on all known structures, deterministic (§15), and need no dependencies.

### 3.2 Why greedy stays exact with shared caps [F]
In all 18 shared-cap cases the two shared ads (for example ad_135 and ad_136 in case_82) sit in **different** scopes, and those scopes hold no other ad. The sets {shared cap} ⊃ {pair} and {scope} ⊃ {pair} then intersect only in single pairs, so the family stays laminar.

Example, case_82, if the parsed shared cap is applied:
- ad_135 ($72 limit) and ad_136 ($53 limit) share a $110 cap.
- Greedy gives $72 + $38 = $110, leaving $15 unallocated.
- Today the probe, without the text rule, gives $72 + $53 = $125 [F probe output]. This is exactly the error P2 must close.

---

## 4. Constraint hierarchy

Constraints are evaluated in this order. The first failure is the recorded reason; later checks still run for the ledger.

| Level | Constraint | Source | Kind | Missing value means |
|---|---|---|---|---|
| L0 | Visibility (`reported_on` ≤ `as_of`; delivery date ≤ `as_of`) | P0 [F] | data filter | — |
| L1 | Scope eligibility (`eligible = 1`, by `scope_id`, never by city name) | case_scopes [F] | gate | ineligible |
| L2 | Ad belongs to the campaign (`ad_source = campaign`); peers never funded | ads [F] | gate | not fundable |
| L3 | Creative compliance (signed creative conditions; media) | text, limit reasons, media (P6) | gate | **[Q2]** before P6: fund and flag, or hold? |
| L4 | Primary evidence status (CONFIRMED, non-zero count) | P0 [F] | gate | pending, unavailable or zero → not fundable |
| L5 | Secondary compliance (§7) | P0 plus request [F] | gate | pending or unavailable → not fundable |
| L6 | Conditional text rules (minimum outcomes, defer-if-pending, only-if-zero) | text (P2) | gate | rule absent → no gate |
| L7 | Active ad limit *L_p* (latest effective ≤ `as_of`; 0 or zero capacity → blocked) | P0 [F] | cap | no row → no ad-level cap |
| L8 | Scope cap *C_s* | case_scopes [F] | cap | NULL → no scope-level cap [A, investigation §1] |
| L9 | Shared caps *h_k* (latest dated value ≤ `as_of`) | text (P2) | cap | absent → none |
| L10 | Discrete booking (blocks, alternatives, bundles) | text plus limit reasons (P3) | structure | absent → continuous |
| L11 | Budget *B* | request [F] | cap | always present |

**Never inferred:**
- A cap of zero from NULL.
- A cap from prose that has no number.
- A transfer of blocked room to another scope. R5: "cannot be transferred" [F text].

---

## 5. Gate order and rejection reasons (machine codes)

| Code | Condition | Can more information change it? |
|---|---|---|
| `scope_ineligible` | L1 | No |
| `peer_ad` | L2 | No |
| `creative_noncompliant` / `creative_unverified` | L3 | Yes, if the creative changes or is inspected |
| `outcome_pending` | L4, PENDING | Yes, when it settles (date from `settles_on`; flag if after the deadline) |
| `outcome_unavailable` | L4, UNAVAILABLE | Yes, when a report arrives |
| `outcome_zero` | L4, confirmed 0 (no cost per outcome; division by zero) | Only with new delivery |
| `secondary_pending` | L5 | Yes, at `settles_on` |
| `secondary_unavailable` | L5 | Yes |
| `secondary_fails_limit` | L5 | Only with new data |
| `below_min_outcomes` | L6 | Yes |
| `deferred_by_rule` | L6 | Yes |
| `blocked_by_limit` | L7, *L_p* = 0 | Yes, at a scheduled release (P0 `LimitResolution.scheduled`) |
| `nonpositive_value` | *w_p* ≤ 0 (net_value) | Yes, if the terms change |
| `no_room` | passed every gate but got $0: budget or caps used by better pairs | Yes, with more budget or room |

---

## 6. Objective metric mapping

### 6.1 Objectives in the data [F]
- `cost_per_outcome`: 452 requests.
- `net_value`: 54 requests (38 with `outcome_value_usd`, 10 with `incentive_cost_usd`, 6 with neither).
- `max_confirmed_outcomes`: 31 requests.

The narrative goals in the briefs (orders, downloads, demos, leads) all go through `success_event`: qualifying outcomes match `success_event` in 500/500 cases [F research R19]. **Clicks, impressions, interactions and funnel events are never the objective.** They are diagnostics only (problem statement: "How many people clicked it is a metric"; "Use … qualifying outcome").

### 6.2 Ranking rate *w_p* and reported value [F formulas: 266/266 sample metrics reproduce]

| Objective | Rank by (*w_p*) | Reported `primary.value` | Unit |
|---|---|---|---|
| `cost_per_outcome` | *q_p* / *c_p* (outcomes per dollar; equivalent to lowest cost per outcome) | round(*c_p* / *q_p*, 2) | USD |
| `max_confirmed_outcomes` | *q_p* / *c_p* | *q_p* | count |
| `net_value` (value given) | (*v* · *q_p* − *c_p*) / *c_p* | *v* · *q_p* − *c_p* (total, not per dollar) | USD |
| `net_value` (incentive only, or neither) | needs contribution terms from text or limit reasons (R11, P2/P3) | per the parsed terms | USD |

Notes:
- **Same denominator everywhere.** Every rate is qualifying outcomes per historical spend of the same pair. Impressions or clicks never enter.
- **Observed versus projected.** *w_p* is observed. Projected counts (blocks: floor(price × *q* ÷ *c*)) exist only in P3 and carry `status: projected` where reported [F contract lists `projected`].
- **`net_value` without a value or terms:** the pair gets `primary.value = null` and `status: unavailable`, and is **not funded**. It is never assumed at 0 or 1. Affects 16 scored cases until P2/P3 parse their terms [F list: case_36 44 59 145 158 245 282 291 296 343 346 470 518 532 569 626].
- **[A]** `max_confirmed_outcomes` ranks the same way as `cost_per_outcome`. No sample contradicts this (37/37), but the two objectives would separate only under minimum-count or discrete rules, which belong to P2/P3.

---

## 7. Secondary metric enforcement

Rules, all deterministic, using Decimal (§15):

1. **Rate.** Σ numerator ÷ Σ denominator × 100 over the pair's deliveries, for the request's `secondary_metric` only [F P0 `secondary`].
2. **Operator.** `<=` passes if rate ≤ limit; `>=` passes if rate ≥ limit. **Both are inclusive** [F research R13 "exactly at the quality floor"; case_382 95/100 at 95%]. Exact Decimal comparison, with no epsilon.
3. **Pending.** `value: null`, `status: pending`, `meets_limit: null`. Not fundable [F: 64/64 sample pending secondaries are shown this way].
4. **Measured zero.** A numerator of 0 with denominator > 0 gives rate 0, CONFIRMED, and a real pass/fail. Shown as `0`, never `null` [F output_json "Use `0` for a measured zero"].
5. **Unavailable.** No report or a zero denominator gives `value: null`, `status: unavailable`, `meets_limit: null`. Not fundable [F contract].
6. **No fallback** to an older settled report [F investigation §3]. P0 keeps `latest_settled_*` for the explanation only.
7. **Other metrics on the same delivery** (P0 `other_secondary`) are ignored unless a text rule adds them as a second gate (case_382 and case_429, "apply separately", P2).
8. **Worst-case bounds** (case_642/643): a text rule (P2) may turn a pending secondary into a fundable one by computing the worst case. This is the **only** path by which a pending secondary is fundable, and it must be written out in the ledger.
9. **Every pair gets a recorded secondary assessment,** funded or not. That record feeds `decision_metrics_json`.

---

## 8. Shared and text constraints: one central mechanism

P1 defines a single `ConstraintSet` per case, built from two sources:

```
ConstraintSet
  caps:  [Cap(kind, members: frozenset[pair], amount: Decimal, source_ids, rule)]
         kinds: budget | scope | ad_limit | shared
  gates: [Gate(pair, code, passed: bool, detail, source_ids)]
  options: [DiscreteOption(...)]        # empty until P3
  flags: [Ambiguity(text_span, reason)] # parsed-but-uncertain text
```

- **Data-derived** (P1): budget, scope caps, active ad limits and blocked status, eligibility, evidence status and secondary gates.
- **Text-derived** (P2): shared caps, minimum outcomes, defer rules, only-if-zero, worst-case bounds, second metrics, contribution terms. P2 adds them through the same constructors. **No code path outside `constraints.py` reads the question text.**
- **No case IDs in code.** Rules key on sentence templates (case_intelligence §7) and record IDs found in the text.
- **Unparsable text.** If a sentence carries a number, date or ID that no template claims, record an `Ambiguity` and apply the **conservative** reading: do not relax any cap; if the text could block funding, hold that pair and flag it. **[Q3]** Confirm this policy: holding loses money when the parse is wrong, while funding risks a hard violation.

---

## 9. Candidate ranking methodology

1. Keep only pairs that passed every gate (§5).
2. Sort by **(−*w_p*, ad_id natural order, scope_id natural order)**. The tie-break is fixed and documented, never left to sort stability or dictionary order.
3. Exact ties in *w_p* are flagged in the ledger (`tie_broken_by_id`). This is important for case_61, where only compliance should separate two ads at the same $8.14 cost per outcome. Once P6 runs, compliance gates remove one of them, and the tie flag lets the evaluator check that the gate, not the ID, decided.
4. Allocation: for each pair in order, *x_p* = min(budget left, scope room, ad limit, room in every shared cap containing *p*). All of these are whole dollars [F], so allocations are whole dollars without rounding [F: 59/59 sample allocations are integers].

---

## 10. Budget reconciliation

- *U* = *B* − Σ *x_p*, computed in Decimal and written as an integer when it is whole. This matches the samples: `"15"`, `"80"` [F].
- Invariants (checked by the verifier):
  - Σ *x_p* ≤ *B*.
  - *U* ≥ 0.
  - *U* + Σ *x_p* = *B* exactly.
  - **Test costs never reduce** *U* [F problem statement: "`unallocated_budget_usd` is calculated from the rollout allocations alone"].
- **Explaining *U*.** Every unallocated dollar gets one or more reasons from the ledger:
  - `all_room_used` (caps bound): lists the binding caps.
  - `no_fundable_candidate`: lists rejection codes.
  - `discrete_remainder` (block price < *B*).
  - `nonpositive_value`.
- **Never** spend to reach 100%.

---

## 11. Decision explanation: the ledger

The ledger is internal, a dataclass serialized to JSON. One per case:

```
CaseDecision
  case_id, objective, budget, unallocated, unallocated_reasons[]
  pairs: [PairDecision]
    ad_id, scope_id, deliveries[], spend, outcomes, primary{name,value,unit,status}
    secondary{name,value,unit,status,operator,limit,meets_limit, numerator, denominator}
    gates: [Gate]            # every gate, pass or fail, with source_ids
    caps:  [cap ids bounding this pair, binding?]
    rank, w_p, tie_broken_by_id
    allocation, reason_code, could_change_with: str|None
    source_ids: [...]        # every record used, each visible at as_of
  constraints: ConstraintSet
  ambiguities: [...]
```

How the outputs are generated from it:
- `allocations_json`: the funded pairs.
- `decision_metrics_json`: every eligible pair, matching the samples, which list all pairs (8 or 10 in the large samples) [F]. Fields: `ad_variant_id`, `scope`, `spend_usd`, `qualifying_outcomes`, `primary`, `secondary`.
- `evidence_refs_json`: the union of `source_ids` with short details, so a cited ID can never be invisible or unused.
- `rationale`: a template from the ledger. The samples are ≤ 256 characters [F].
- `creative_recommendations_json` and `comparisons_json`: out of P1 scope (P4/P6/P7). P1 writes `[]`.

**No extra CSV columns.** The header is exactly the 8 columns in `dataset/output.csv` [F].

---

## 12. Independent verification design

### 12.1 Independence
The verifier **does not import** `temporal.py`, `evidence.py` or the optimizer. It re-reads raw rows through `Dataset`, using only the loader, and re-implements:
- visibility;
- latest-report selection;
- limit dating;
- the secondary calculation;

each in its own short code. Disagreement with P0 or P1 is itself a finding. P0's `invariants.py` already follows this pattern.

### 12.2 Hard checks (any failure means an invalid row)
1. Every funded scope is eligible and belongs to the case.
2. Every funded ad is a campaign ad with a visible delivery in that scope.
3. *x_p* ≤ active ad limit; no funding of a blocked pair.
4. Σ in a scope ≤ scope cap (when one exists).
5. Σ in each shared cap ≤ its amount (once P2 parses them).
6. Funded pairs have CONFIRMED primary evidence and secondary `meets_limit == true` (or a documented worst-case rule).
7. *U* = *B* − Σ *x* exactly, with *U* ≥ 0.
8. No duplicate (ad, scope) rows in `allocations_json`.
9. Every cited `source_id` exists and has `reported_on` ≤ `as_of` (or is a static ID: ad, scope, case).
10. Every reported metric value recomputes from the cited records.
11. JSON structure: each `_json` cell is an array of objects with the required keys; `null` for pending, `0` for a measured zero; header, case-ID coverage, UTF-8, LF, compact JSON [F SUBMISSION.md].

### 12.3 Optimality checks (quality, not validity)
- **Exchange certificate (every case).** For each funded *j* and each better-ranked *i* with *w_i* > *w_j*, some constraint containing *i* but not *j* must be tight. Otherwise moving $1 from *j* to *i* improves the plan: a **missed opportunity**. This is necessary and sufficient for optimality in laminar packing LPs [A, standard result; verified empirically below].
- **Exact enumeration (n ≤ 6).** Enumerate LP vertices: choose *n* tight constraints from at most ~14, which is ≤ 3,003 systems, each solved by substitution because the matrix entries are 0/1. Compare objective values. For the 10-pair samples, rely on the exchange certificate and the 37/37 parity.
- **Discrete cases.** Re-enumerate all subsets independently.
- **Unspent-money check.** If *U* > 0 while some passing pair has slack in every cap that contains it, that is a missed opportunity, unless a reason in the ledger explains it.

### 12.4 Output of the verifier
For each case: `hard_violations[]` and `quality_findings[]`, each with a code, the records involved and the dollar amount. These feed `evaluation/evaluation.md` (one verdict per case) later.

---

## 13. Adversarial test matrix

Real case IDs were checked against the data in this session [F]. "Synthetic" means a `Dataset.from_rows` fixture.

| # | Scenario | Fixture | Expected | Layer |
|---|---|---|---|---|
| 1 | Eligible ad, no scope cap, no ad limit | **case_38** (scope_329) plus synthetic | Bounded by the budget only; no crash; no implicit $0 | P1 |
| 2 | Several ads sharing one cap | **case_82** (shared $110, text) for P2; samples **case_16 / case_26** (scope cap shared by ads) for P1 | case_82: $72 + $38, $15 unallocated; samples: next-best fills the leftover room | P1 / P2 |
| 3 | Ad limit below the scope cap | **case_01** scope_110: cap $70, ad_12 limit $55 | ad_12 gets $55 (sample) | P1 |
| 4 | Blocked by secondary failure | **case_01** ad_13 in scope_110 (3/25 = 12% > 10%) | Not funded; `secondary_fails_limit` | P1 |
| 5 | Pending secondary | **case_01** ad_12 in scope_29; **case_85** (settles after the deadline) | `null`/`pending`/`null`; not funded | P1 |
| 6 | Measured zero | **case_55** (outcome confirmed 0); synthetic secondary 0/17 | Outcome 0 → `outcome_zero`, cost per outcome `null`/`unavailable`; secondary 0 → value `0`, passes | P1 |
| 7 | Several ads competing for a small budget | **case_43**; synthetic (3 pairs, B < Σ limits) | Best rate first; strict order | P1 |
| 8 | Most-clicked ad is not the best | **case_43** scope_333: ad_42 has 252 clicks at $7.54 per outcome; ad_41 has 146 clicks at $4.15 | ad_41 ranks first | P1 |
| 9 | Full-budget alternative booking | **case_59** (B = $135, blocks $135 each) | One alternative only; ad_101 by net contribution (research R11) | P3 |
| 10 | A/B test with insufficient evidence | **case_85** (treatment pending past the deadline); **case_219** (contaminated arm) | No credit; propose a test | P4 |
| 11 | Same ad in several eligible scopes | **case_01** ad_12 in scope_29 and scope_110 | Separate pairs, separate gates and caps | P1 |
| 12 | Several constraints at once | **case_82** (limit history + shared cap + test design) | All satisfied together | P1 + P2 |
| 13 | Strong rate but too few qualifying outcomes | **Synthetic only.** [F] No settled scored candidate is below its minimum N (research R9); the rule binds only on pending ads (**case_139**) | `below_min_outcomes`; remainder unallocated | P2 |
| 14 | Nothing fundable | **case_429** (probe funds nothing); **case_639** (needs media gate); **case_34** (budget 0) | `[]`, *U* = *B*, explicit reasons | P1 (P6 for 639) |
| 15 | Best plan leaves money unallocated | **case_139** ($80 to ad_42, $80 left); **case_01** ($15 left) | *U* > 0 with a reason; never forced spending | P1 |
| 16 | Exact tie | **case_61** (ad_63 and ad_64 at $8.14) | Tie flagged; compliance decides once P6 runs | P1 / P6 |
| 17 | `>=` exactly at the floor | **case_382** (95/100 against 95%); synthetic | Passes (inclusive) | P1 |
| 18 | net_value pair with negative net | Synthetic | $0; `nonpositive_value` | P1 |
| 19 | net_value with no value given | **case_59**, **case_145** | `unavailable`; not funded until terms are parsed | P1 → P2/P3 |
| 20 | Pair with 2 deliveries, one pending | Synthetic; **case_58** pattern | Pair pending; not funded | P1 |
| 21 | Twin consistency | All 171 twin pairs | Same question, different evidence → outputs may differ; no output can depend on question text alone where the evidence differs | Evaluator |
| 22 | Verifier catches a planted violation | Synthetic plans: over cap, ineligible scope, invisible ref, *U* mismatch | Each one reported as a hard violation | Verifier |
| 23 | Verifier catches a missed opportunity | Synthetic plan that funds the worse pair first | `quality_findings` with the dollar amount | Verifier |

**Gate for P1:**
- 37/37 sample allocations and the `decision_metrics_json` numbers match.
- 0 hard violations on all 537 cases.
- 0 exchange-certificate failures.
- Every test above passes. Rows 9, 10, 13 and 19 pass at their stated layer.

---

## 14. Module architecture (new code only; P0 untouched)

```
code/campaign_agent/
  records.py dataset.py temporal.py evidence.py invariants.py   # P0 (unchanged)
  allocation/
    candidates.py   # CaseEvidence -> PairEvidence (aggregation, §2.2)
    metrics.py      # Decimal primary/secondary values and statuses (§6, §7)
    constraints.py  # ConstraintSet builder: data-derived now, text-derived hook for P2 (§8)
    gates.py        # ordered gate evaluation with reason codes (§5)
    optimizer.py    # greedy plus discrete enumeration; deterministic order (§3, §9)
    ledger.py       # CaseDecision / PairDecision dataclasses, JSON (§11)
    render.py       # ledger -> output.csv row (allocations, metrics, refs, rationale)
  verify/
    recompute.py    # independent raw-row recomputation (§12.1)
    checks.py       # hard and quality checks (§12.2, §12.3)
code/main.py        # CLI: build -> decide -> verify -> write output.csv (later phase)
code/tests/test_alloc_*.py, test_verify_*.py
```

Design choices:
- **Stdlib only.** `decimal`, `dataclasses`, `itertools`. No LP/MILP libraries (§3) and no LLM in any calculation.
- **An optional LLM later (P9) only rewrites `rationale` text from the ledger.** The numbers are always copied from the ledger, and the CSV must be reproducible without it.
- **Data flows one way:** evidence → candidates → constraints/gates → optimizer → ledger → render. The verifier reads the dataset and the rendered row, never the optimizer's internals.

---

## 15. Runtime and reproducibility

- **Runtime.** P0 builds evidence for all 537 cases in about 0.6 s [F]. The allocation work is microseconds per case, and vertex enumeration in verify adds well under 1 s in total. Target: the full run under 5 s on one core.
- **Memory.** The whole dataset fits in memory (8 small tables) [F].
- **Data access.** One read-only load per run, then in-memory indexes [F P0]. No per-case SQL. No caching by question text (171 twins, research §0).
- **Deterministic order.** Natural sort of IDs everywhere (P0 does this already); an explicit tie-break (§9); no `set` iteration in output paths.
- **Money in `Decimal`:**
  - Cost per outcome uses `quantize(Decimal('0.01'), ROUND_HALF_EVEN)`. **[Q4]** Python's `round()` on floats matched 240/240 sample cost-per-outcome values; HALF_EVEN versus HALF_UP has not been tested on an exact `.xx5` value. The writer should check both on the full run and report any row where they differ.
  - Rates and limits are compared exactly in Decimal.
  - Integers are written without `.0` where the samples do so.
- **Reproducibility check.** Hash the ledger and CSV over the full run twice, from two working directories. The P0 digest pattern already exists.
- **No unavoidable nondeterminism** in P1. Future media analysis with a model (P6) would be cached per media file and recorded in `usage_report.md`.

---

## 16. Known limitations (after P1, before later phases)

| Limitation | Cases | Covered by |
|---|---|---|
| Text rules not parsed (shared caps, minimum outcomes, defer, only-if-zero, worst case, second metric, contribution) | ~144 | P2 |
| Blocks, alternatives and bundles | 28 | P3 |
| net_value without `outcome_value_usd` | 16 | P2/P3 |
| A/B interpretation (isolation, pooling, contamination) | 96 | P4 |
| Creative compliance from media | 70 | P6 |
| Test feasibility (cost, timing) | 64 | P7 |
| Uncapped-scope semantics only supported, not confirmed | 73 | [Q] investigation §1 |
| Pooling A/B arm deliveries for allocation | 10 pairs | [Q1] |

Until P2/P3 land, P1 output for those cases is **conservative**: it never violates a data constraint, but it may miss a text constraint. The verifier reports those cases as `text_rules_pending` so they are never silently treated as correct.

---

## 17. Implementation roadmap (pending approval)

| Step | Deliverable | Exit test |
|---|---|---|
| P1.1 | `candidates.py`, `metrics.py`, plus tests | Sample `decision_metrics_json` values reproduced (266/266) |
| P1.2 | `constraints.py` (data-derived), `gates.py`, plus tests | Reason code for every rejected sample pair |
| P1.3 | `optimizer.py` (greedy; discrete hook empty), `ledger.py` | 37/37 sample allocations; matrix rows 1–8, 11, 14–18, 20 |
| P1.4 | `verify/` (independent recompute, hard and quality checks) | Matrix rows 22–23; 0 hard violations and 0 certificate failures on 537 cases |
| P1.5 | `render.py` and a minimal `main.py` writing the core columns (other JSON columns `[]`) | Header, 500 rows, JSON validity; reproducible hash ×2 |
| then | P2 text rules → P3 discrete → P4 A/B → P6 media → P7 feasibility → evaluator and reports | Per case_intelligence §8 |

**Decisions needed before P1.1:**
- **Q1:** pool A/B arm deliveries for allocation?
- **Q2:** creative gate before P6: fund and flag, or hold?
- **Q3:** conservative handling of unparsed text: hold or fund?
- **Q4:** rounding mode.
- Also confirm the uncapped-scope interpretation (investigation §1).
