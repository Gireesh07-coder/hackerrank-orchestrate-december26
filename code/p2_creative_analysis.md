# P2-C: Creative Inspection and Recommendation Analysis

Labels: **[C]** confirmed (including assets I actually inspected); **[S]** strongly supported; **[U]** unresolved.

**Nothing below claims visual content that was not inspected.** Inspected assets are listed in §3 with what was seen. Every other visual statement is marked not inspected.

---

## 1. Asset inventory [C]

| Fact | Value |
|---|---|
| Media files | 88 under `dataset/media/<brand>/`: 60 `.jpg`, 28 `.mp4`, 23 MB in total |
| Ads | `ads.sqlite`: 207 campaign ads (67 distinct media paths) and 14 peer ads (14 paths) |
| Text-only ads | ads with an empty `media_path` (for example ad_58 and ad_61 in case_326/599) |
| Ad fields | `ad_copy`, `cta`, `media_path`, `brand`, `campaign_id`, `ad_source` |
| Video segments | `video_segment_metrics`: 594 segments over 270 deliveries. Fields: `segment_start_ms`, `segment_end_ms`, `playbacks_at_start`, `playbacks_at_end`, `cta_clicks`, `reported_on`. Times are from the start of the original video (statement) |
| Shared media | Several ads share **one** media file and differ only in copy or CTA, or in the **played window** (for example ad_192 and ad_193 both use `starbucks/scheduled-pickup-1094349916323568.mp4`; ad_200 and ad_201 both use `jbl/soundgear-sisters-training-1022795287549995.mp4`) |
| Tooling | `ffmpeg`, `ffprobe`, ImageMagick `identify` and Pillow 13 are installed. Frame extraction needs **no new dependency** |

---

## 2. The 128 creative-held candidates, by what resolves them [C classification]

P1.2 holds 128 candidates in 66 cases with `creative_inspection_required`; for 127 of them it is the primary reason.

| Group | Cases | Candidates | Source text | What would resolve it | Resolvable from available evidence? |
|---|---|---|---|---|---|
| **G1 Question: "Placement approval requires the shipped creative to use X"** | 20: case_61 64 132 157 171 242 257 267 276 304 326 407 451 452 516 572 581 595 599 610 | 40 | question | Match X against copy, CTA, file name **and** the image or footage | Yes, by inspection. Metadata tokens give a unique best ad in 18/20 (§4); case_157 and case_599 tie on metadata |
| **G2 Limit: trafficking handoff, "apply the limit to the footage that actually played"** | 20: case_71 86 126 127 192 216 228 246 249 268 376 379 391 394 397 435 456 536 612 627 | 40 | `ad_limits.reason` | Played window from `video_segment_metrics` for each arm's delivery, plus frames from that window against the clause | Yes. Windows are deterministic; frame content needs inspection |
| **G3 Limit: trafficking handoff, "check the media as served"** (stills) | 9: case_78 93 241 305 409 454 455 579 588 | 18 | `ad_limits.reason` | Inspect the image (colour, product, cover label, body-copy language) | Yes, by image inspection. case_455 (Telugu body copy) is decided by `ad_copy` text |
| **G4 Limit: per-ad sign-off pair ("cross-check this unit against the same placement sign-off")** | 10: case_75 101 103 162 188 236 237 303 513 625 | 20 | `ad_limits.reason` | Clause-by-clause against copy, CTA, image or footage | Mostly yes (CTA and caption clauses are structured; visual clauses need inspection) |
| **G5 Crop-only render** ("only cleared render … is the top 76% … Both historical arms used the full uncropped image") | case_52, case_457 | 4 | `ad_limits.reason` | **No.** Funding requires shipping a crop that was never delivered; no historical evidence covers it | Not resolvable from evidence. Keep the hold and recommend the crop as a creative edit [S] |
| **G6 Storefront must run in full** | case_639 | 2 | question | Inspected (§3): the image prints a non-Panchvati address in the bottom quarter, and the question forbids crops | Resolved by inspection: **non-compliant**; keep the hold; fund nothing [C] |
| **G7 Misclassified test-slot quote (P1.2 defect)** | case_50, 88, 433, 459 | 4 | `ad_limits.reason` | The text is test logistics ("Signed placement clearance for the current rollout. The separate New York test slot …"; "Both slots attach to this general PDF version … Standard costs $28 …"). There is no creative condition | Not a creative hold at all. The P1.2 rule needs fixing (D2) |

**Totals:** G1–G4 = 118 candidates and 59 cases are resolvable by evidence-backed inspection. G5 + G6 = 6 candidates stay held. G7 = 4 candidates are wrongly held.

---

## 3. Assets actually inspected in this phase [C]

| Asset | How | What was seen | Consequence |
|---|---|---|---|
| `starbucks/scheduled-pickup-1094349916323568.mp4` (10.0 s) | frames at 0.5, 2, 3.5, 5 and 7 s | 0.5–2 s "Coffee break? We've got you." with a person and a drink. **3.5 s "Order ahead in the app" with a hand holding a phone.** 5–7 s "Pick the time that works for you" with a pickup-time selector ("3–6 mins or schedule", "11:10–11:15") | Consistent with the sample references case_01 "00:03–00:04" (video-segment_02, 3000–4000 ms) and case_34 "00:04–00:07.8". **case_249:** ad_192 played 0–3.9 s (it fits the 4-second slot and includes the 3.5 s order-ahead frame) and ad_193 played 0–10.0 s (exceeds the slot). **case_394:** the selector requirement is met by ad_193's 0–10.0 s window, not by ad_192's 0–3.9 s window |
| `jbl/soundgear-sisters-training-1022795287549995.mp4` (53.9 s) | frames at 1, 2.5, 4, 32, 33.5 and 35 s | ad_200 window 0.4–4.4 s: a woman **facing the camera outdoors**, caption "Signed up for a 5K with my runner sister… accidentally joined training camp". ad_201 window 31.7–35.8 s: a group street run, then a **side profile with the blue open-ear clip visible** | case_71 (training story, forward-facing, "fit-only side profile does not satisfy"): ad_200 complies and ad_201 does not. case_192 (side-on view of the blue clip while moving): ad_201 complies |
| `nike/air-monarch-work-3422506447952881.jpg` (ad_218) | full image | An all-black shoe with a black Swoosh | case_588 (black SKU, all-black shoe): ad_218 complies. case_78 (light upper, contrasting Swoosh): ad_218 does not |
| `nike/air-monarch-on-and-off-field-1362780035846833.jpg` (ad_219) | full image | A white upper with a navy Swoosh | case_78: ad_219 complies. case_588: ad_219 does not |
| `draftkings/football-season-app-1321092556798997.jpg` (ad_64) | full image | "This player won $50,000 with one $3 lineup", a lineup screenshot, NFL branding | case_61 ("football-season first-app-session explainer"): the file name and copy ("see what the first session looks like") match. The image is a contest-result creative rather than a session walkthrough. [U] Whether "explainer" is satisfied by copy plus file name is a policy question (D3) |
| `draftkings/battle-royale-app-1697032385453118.jpg` (ad_63) | full image | "Introducing Battle Royale" title card | case_257 ("Battle Royale first-session explainer"): matches by title. case_61: does not match |
| `amul/nashik-scooping-parlour-1931441694681199.jpg` (ad_71, ad_167, ad_188) | full image | An Amul parlour storefront. Text "Your favourite flavours, now closer to you". **Printed address "Plot No.-29, Gutta No-170, Mahaveer Nagar CIDCO, Waluj Mahanagar, Sambhajinagar, Maharashtra-431136"** in about the lowest 20% of the image | case_639: the image must run in full and shows another store's address, so it is non-compliant. case_638: the signed top-76% crop removes the address, so it is compliant **with the crop** (P1.3 currently funds ad_188 $150 without the crop being stated, so the recommendation must require the crop). **case_595:** metadata favours ad_71 ("Panchvati, Nashik" copy) **but the storefront shows a Sambhajinagar address**. This is a trap that metadata-only matching would miss |

Not inspected in this phase: the other 81 media files. No claim is made about their content.

---

## 4. Metadata-only matching is not sufficient [C]

Token overlap between the G1 requirement phrase and (copy + media file name) gives a unique best ad in 18 of 20 cases. For example:
- case_64: "views-without-conversions" matches ad_132's file name;
- case_610: "open-ear earbuds still" matches ad_123.

It fails or misleads in:
- **case_157** (tie: "first app order browsing wording and visual");
- **case_599** (tie: text-only ads; "calendar-first text proof with no checklist" needs reading the copy);
- **case_595** (metadata picks ad_71, but its image prints the wrong address; §3).

**Conclusion.** Metadata can **shortlist** a compliant ad. It must not release a hold without a content check of every clause.

---

## 5. Proposed creative-hold release policy (for decision D3) [S]

A hold is released for a candidate only when an **inspection record** exists with:
1. Each requirement clause as text, from the question or the limit reason, split into sentences. Exclusion clauses count ("A live performer opening is outside this booking").
2. For each clause: verdict (`satisfied`, `violated` or `cannot_determine`), method (`copy`, `cta`, `filename`, `image`, `video_window`), evidence (exact copy line, image detail, or timestamp range within the **played** window from `video_segment_metrics`), and `source_id`s (the `ad_*`, `video-segment_*` and `ad-limit_*` IDs).
3. **All clauses `satisfied`, with no `cannot_determine`.** Otherwise the hold stays.
4. The record is immutable, hashed and stored with the inspector identity (deterministic rule, model name and version, or human reviewer).
5. A violated clause turns the hold into a rejection (`creative_noncompliant`). An unresolved clause keeps the hold (`creative_unverified`).

Inputs are deterministic: segment windows, frame timestamps, copy and CTA strings. Only the visual judgement of a frame or image needs a perceiver: a vision model call or a recorded human review (D4).

Under no policy does "looks suitable" alone release a hold.

---

## 6. Creative recommendations: when and what

**Triggers** (from the samples and the statement):
1. The question asks for an edit, a test, an idea from a peer, or a new creative or brief.
2. A creative condition makes the funded ad depend on a change (G5 crop, case_638 crop).
3. A completed comparison is confounded or treatment-unverified and the question asks what to isolate next.
4. An A10 follow-up condition is met.

**Schema** (contract plus the sample superset): `ad_variant_id` (`null` for a new idea), `element`, `proposed_change`, `reference` (timestamp "mm:ss–mm:ss" from segment ms, image detail, or exact copy line), `reason`, `source_id`.

| Kind | Element and reference source | Example |
|---|---|---|
| Video opening edit | Segment with the highest CTA clicks per playback, or the requested element. Reference = segment bounds | case_34 "00:04–00:07.8", video-segment_473, 29 clicks / 549 starts |
| Copy line edit | Exact sentence from `ad_copy` | case_636 second sentence |
| Image composition edit | Inspected image detail | case_32 "one Da Hong Pao oolong cup" |
| Compliance edit | Required crop or render from the limit reason | case_638: display only the top 76% (removes the Sambhajinagar address); case_52 and case_457 |
| Peer idea | Peer `ad_copy` line, cited, with a benchmark-invalid note | case_33 (Meesho free-delivery line bundled with a discount) |
| New-creative brief | Scene, headline, CTA, citing the creatives and results it builds on | case_275 (Ford Pro peer); 11 approximate brief asks |

**Rules:**
- Do not emit a recommendation without a reference that has a `source_id` [S, R10].
- Visual references require an inspection record (§5).
- Timestamp formatting follows the samples: "00:03–00:04" (segment 3000–4000 ms) and "00:04–00:07.8" (fractional seconds kept). [U] The exact formatter for ms values like 7800: the sample shows "00:07.8".

---

## 7. Unresolved items

| ID | Question |
|---|---|
| D3 | Release policy (§5): approve the clause-complete inspection record as the only release path? |
| D4 | Perceiver: a run-time vision model (needs a key; cost goes into `usage_report.md`), a reviewed and committed inspection ledger, or deterministic-only, which keeps G1–G4 held? |
| U1 | case_61 type: does copy plus file name satisfy "explainer" when the image itself is a contest-result creative? |
| U2 | G5: fund with a mandatory crop recommendation, or keep the hold because the crop has no performance history? The text says the crop is the "only cleared render", and case_638's question says the team "can ship" it. The proposal: case_638 funds with the crop (current P1.3 result); case_52 and case_457 stay held unless the question confirms the crop can ship |
