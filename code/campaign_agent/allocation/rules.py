"""Explicit, testable rules for question text and ad-limit reason text (P1.2).

Every rule is a named regular expression taken from a sentence template that
actually occurs in the dataset (see code/p1_allocation_architecture.md and the
sentence inventory in the P1.2 log entry). Nothing here is inferred by a
model. A sentence is classified as exactly one of:

* a **constraint** rule: changes what may be funded or how (``kind="constraint"``);
* a **structure** rule: discrete booking structure (blocks, alternatives, fixed options);
* a **parameter** rule: data for later phases (test floors, follow-up conditions);
* a **confirmation** rule: restates a default the engine already applies
  (cross-checked against the request where it carries a number);
* an **informational** template (outcome definitions, report requests);
* **unclassified**. An unclassified sentence that contains restriction
  vocabulary becomes an ``Ambiguity`` (engineering decision Q3).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

_N = r"(\d+(?:\.\d+)?)"
_DATE = r"(\d{4}-\d{2}-\d{2})"
_AD = r"(ad_\d+)"
_WORDNUM = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10}


def _int(tok: str) -> int:
    tok = tok.lower()
    return _WORDNUM[tok] if tok in _WORDNUM else int(tok)


@dataclass(frozen=True)
class Rule:
    rule_id: str
    kind: str              # constraint | structure | parameter | confirmation | info
    pattern: "re.Pattern"
    fields: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedRule:
    rule_id: str
    kind: str
    sentence: str
    params: Tuple[Tuple[str, str], ...]

    def get(self, key: str) -> Optional[str]:
        return dict(self.params).get(key)


@dataclass(frozen=True)
class Ambiguity:
    sentence: str
    reason: str
    referenced_ids: Tuple[str, ...]


@dataclass(frozen=True)
class QuestionParse:
    sentences: Tuple[str, ...]
    rules: Tuple[ParsedRule, ...]
    directives: Tuple[str, ...]      # report requests / restated default procedure (audited, non-binding)
    unclassified: Tuple[str, ...]
    ambiguities: Tuple[Ambiguity, ...]

    def of(self, rule_id: str) -> Tuple[ParsedRule, ...]:
        return tuple(r for r in self.rules if r.rule_id == rule_id)

    def has(self, rule_id: str) -> bool:
        return any(r.rule_id == rule_id for r in self.rules)


def _r(rule_id, kind, regex, *fields):
    return Rule(rule_id, kind, re.compile(regex), tuple(fields))


# Order matters only for documentation; each sentence takes the first full match.
QUESTION_RULES: Tuple[Rule, ...] = (
    # ---- constraints
    _r("min_confirmed_outcomes", "constraint",
       r"^Require at least (\d+) confirmed outcomes before funding an unproven option\.$", "n"),
    _r("shared_cap_members", "constraint", rf"^The shared cap covers {_AD} and {_AD} together\.$", "ad_a", "ad_b"),
    _r("shared_cap_value", "constraint",
       rf"^The shared cap published and effective on {_DATE} (was|is) \${_N}\.$", "date", "tense", "amount"),
    _r("audited_rate_floor", "constraint", rf"^The audited rate must be at least {_N}%\.$", "limit"),
    _r("zero_second_metric", "constraint", r"^Require zero (.+?) in the separate (.+?) review\.$", "what", "review"),
    _r("creative_prerequisite", "constraint",
       r"^Placement approval requires the shipped creative to use (.+)\.$", "requirement"),
    _r("contribution_terms", "constraint",
       rf"^The signed contribution terms published and effective on {_DATE} are \${_N} per qualifying unit "
       rf"for {_AD} and \${_N} for {_AD}\.$", "date", "amount_a", "ad_a", "amount_b", "ad_b"),
    _r("worst_case_cohort", "constraint",
       r"covers a fixed (\d+)-[\w-]+ cohort: (\d+) have been adjudicated and (\w+) are unresolved\.$",
       "cohort", "adjudicated", "unresolved"),
    _r("worst_case_bound", "constraint",
       r"^The reconciler confirmed that each unresolved [\w-]+ can add at most one [\w-]+ and that the "
       r"denominator stays (\d+)\.$", "denominator"),
    _r("worst_case_observed", "constraint",
       r"^The audit handoff records (\d+) [\w-]+ among the (\d+) adjudicated [\w-]+\.$", "observed", "adjudicated"),
    _r("worst_case_requirement", "constraint",
       rf"^Require the (.+?)[’']s worst-case rate to be at or below the {_N}% limit before spending today\.$",
       "variant", "limit"),
    # ---- structures
    _r("block_at_most_one", "structure", r"^Book at most one complete block at its signed amount\.$"),
    _r("block_no_partial", "structure", r"^No partial blocks\.$"),
    _r("block_projection", "structure",
       r"^For each block, divide its quoted budget by the historical spend on that ad and multiply by the "
       r"qualifying outcomes from that same delivery\.$"),
    _r("block_round_down", "structure", r"^Round the projected count down to a whole outcome\.$"),
    _r("alternatives_full_budget", "structure", r"^The reservations are full-budget alternatives\.$"),
    _r("alternatives_positive_net", "structure",
       r"^Use at most one and leave the budget unallocated if neither offers positive net value\.$"),
    _r("alternatives_projection", "structure",
       r"^For each, project whole qualifying outcomes by multiplying its reservation price by historical "
       r"outcomes per historical ad dollar and rounding down\.$"),
    _r("alternatives_net_formula", "structure",
       r"^Use the signed contribution per qualifying order before incentives, subtract the per-order incentive "
       r"in this request, then subtract the reservation price from total contribution\.$"),
    _r("fixed_option_plan", "structure",
       r"(offers \w+ fixed booking options|^Buy each option at most once\.$|^The bundle overlaps both standalone "
       r"buys\.$|cannot be prorated\.$|secondary limit to the rollout using its combined projected)"),
    _r("one_more_block", "structure", rf"^We can run one more \${_N} block for (.+)\.$", "amount", "partner"),
    _r("single_booking_choice", "structure",
       r"(can book just one|can reserve only one|has reserved one .+ media block|can buy one .+ block|"
       r"Which signed block should it reserve|Use the signed block quotes|Compare the two signed reservations|"
       r"Which of the two fixed reservations|Pick the block expected|Which full placement yields|"
       r"compare the whole bookings|choose the better economic booking|Which signed booking supports|"
       r"choose which version to reserve)"),
    _r("creative_must_run_in_full", "constraint",
       r"^The storefront image must run in full because production is locked until after the deadline\.$"),
    _r("dual_safety_gate", "constraint",
       r"^(Spend only if both safety checks pass|Require a clean live-mode audit and a first-attempt routing audit "
       r"that passes the floor)\.$"),
    _r("secondary_cap_every_market", "confirmation",
       rf"^There is also a {_N}% [\w-]+ cap in every funded market\.$", "limit"),
    # ---- parameters for later phases
    _r("followup_only_if_settled_zero", "parameter",
       rf"^Account note: Recommend a follow-up creative test for {_AD} only if the current cohort has a "
       r"settled count of zero\.$", "ad"),
    _r("test_media_floor", "parameter",
       rf"^A useful comparison requires at least \${_N} of media per arm(?: plus a one-time \${_N} setup fee)?\.$",
       "per_arm", "setup_fee"),
    _r("reference_extract", "parameter", r"^Use (delivery_\d+) as the reference extract for this review\.$",
       "delivery"),
    # ---- confirmations of defaults (cross-checked where numeric)
    _r("settled_historical_rate", "confirmation", r"^Use the settled historical secondary rate to check eligibility\.$"),
    _r("defer_if_latest_pending", "confirmation",
       r"^If the latest audit is pending, defer that ad and use the settled eligible alternative if available\.$"),
    _r("latest_snapshot_even_if_pending", "confirmation",
       r"Use its latest published snapshot even if reconciliation is pending\.$"),
    _r("secondary_cap_restated", "confirmation", rf"caps the (.+?) at {_N}%\?$", "metric_text", "limit"),
    _r("budget_restated", "confirmation",
       rf"(?:earns the next|has|the last|split|Divide the|Where should the next|with|go into) \${_N}\b", "amount"),
    _r("fund_up_to_caps", "confirmation",
       r"^Use the mature evidence to fund the approved rollout placements in .+ up to their applicable caps\.$"),
    _r("use_sqlite_caps", "confirmation", r"^Use the SQLite scope and current ad caps\.$"),
    _r("use_available_room", "confirmation",
       r"^Account note: Use the available room in each approved market where the delivery-level results "
       r"support it\.$"),
    _r("contribution_use", "confirmation",
       r"^Calculate value using the signed contribution per qualifying unit for each product\.$"),
    _r("contribution_note", "confirmation", r"^These amounts already reflect returns and offer credits\.$"),
    _r("objective_restated", "confirmation",
       r"^This request is to maximize the contribution from .+ while preserving our service limit\.$"),
    _r("test_media_offer", "parameter", rf"can reserve an experiment at \${_N} of media for each arm\.$", "per_arm"),
    _r("apply_separately", "confirmation", r"apply separately\.$"),
    _r("secondary_limit_reference", "confirmation",
       r"\b(return|returns|cancellation|transfer-failure|failure|no-show|substitution|uninstall|verification|"
       r"quality|publication|delivery-success)( [\w-]+)? (ceiling|floor|limit|limits)\b|"
       r"^Apply the operator in the request|pass the floor by|passes the floor|clear the publication floor|"
       r"minimum share of relevant companies|first-attempt routing requirement|governs eligibility"),

    _r("no_new_reports", "confirmation", r"assume no new reports after the request cutoff\.$"),
)

# Outcome-definition sentences ("Count ...", "Credit ...", "Divide ... by ...") define the success event or
# the secondary metric that the data already encodes; they never restrict funding.
DIRECTIVE = re.compile(
    r"^(Explain|Say|Report|Suggest|Propose|Summarize|Give|Show|Identify|Compare|Check|Reconcile|Use the|Using only|"
    r"Pick|Rank|Draft|Then|Work out|Read|Match|Find|Review|Tell|Decide|State|Specify|Design|Recommend|Inspect|"
    r"Recover|Translate|Put together|Look at|For each booked cohort|Before releasing|Reserve the|First book)\b|\?$")

DEFINITION = re.compile(r"^(Count|Credit|Divide|An? [\w’' -]+ (counts|order counts)|The account counts|It excludes|"
                        r"Billing will credit|The audit includes|A corrected retry can count|Give the ad credit only)\b")

# Restriction vocabulary. An unclassified sentence with any of these becomes an Ambiguity.
RESTRICTION_WORDS = re.compile(
    r"\b(must|require[sd]?|requirement|only if|at most|at least|no more than|cap(?:s|ped)?|limit(?:s|ed)?|"
    r"ceiling|floor|block|reserve[ds]?|alternatives?|exclude[sd]?|do not|don[’']t|cannot|can[’']t|never|"
    r"shared|minimum|maximum|defer|hold|indivisible|bundle)\b", re.I)

_IDS = re.compile(r"\b(?:ad|scope|delivery|ab-test)_\d+\b")

_SPLIT = re.compile(r"(?<=[.?!])\s+(?=[A-Z‘'\"“])")


def split_sentences(text: str) -> Tuple[str, ...]:
    return tuple(s.strip() for s in _SPLIT.split(text.strip()) if s.strip())


def _match(rule: Rule, sentence: str) -> Optional[ParsedRule]:
    m = rule.pattern.search(sentence)
    if not m:
        return None
    vals = m.groups()
    params = tuple((f, v) for f, v in zip(rule.fields, vals) if v is not None)
    return ParsedRule(rule.rule_id, rule.kind, sentence, params)


def parse_question(text: str) -> QuestionParse:
    """Classify each sentence. Precedence: rule match > outcome definition > restriction ambiguity > other."""
    rules: List[ParsedRule] = []
    unclassified: List[str] = []
    ambiguities: List[Ambiguity] = []
    directives: List[str] = []
    sentences = split_sentences(text)
    for s in sentences:
        hits = [p for p in (_match(r, s) for r in QUESTION_RULES) if p]
        if hits:
            rules.extend(hits)
            continue
        if DEFINITION.search(s):
            continue
        if DIRECTIVE.search(s) and not _IDS.search(s):
            directives.append(s)
            continue
        if RESTRICTION_WORDS.search(s):
            ambiguities.append(Ambiguity(s, "unparsed_restriction", tuple(sorted(set(_IDS.findall(s))))))
        unclassified.append(s)
    return QuestionParse(sentences, tuple(rules), tuple(directives), tuple(unclassified), tuple(ambiguities))


# ------------------------------------------------------------ limit reason text

LIMIT_FAMILIES: Tuple[Tuple[str, "re.Pattern"], ...] = (
    ("indivisible_block", re.compile(r"Signed indivisible booking for the next flight: \$(\d+(?:\.\d+)?) total")),
    ("finance_terms", re.compile(r"Signed account finance terms for this full \$(\d+(?:\.\d+)?) booking\. "
                                 r"Contribution is \$(\d+(?:\.\d+)?) per qualifying order")),
    ("not_approved_current", re.compile(r"Not approved for the current booking")),
    ("provisional", re.compile(r"^(Earlier provisional|Provisional|Preliminary|The preliminary|The provisional|"
                               r"The unsigned|The initial|The first quote|The working draft|The earlier|The mock-up)")),
    ("next_window", re.compile(r"^(Next |The next|Motion inventory resumes|Both styles are expected|Talent clearance "
                               r"for the live booth returns|The live talent placement switches|The dealer calendar "
                               r"replaces|The cover slot is withdrawn)")),
    ("operations_approval", re.compile(r"^Updated operations approval for ")),
    # Test-slot logistics quoted in an ad-limit row (dates, per-arm floors, fees, delivery/review days).
    # They describe a separate experiment slot, not a condition on the rollout creative (P2.0 / D2).
    ("test_slot_terms", re.compile(r"^Signed placement clearance for the current rollout\. The separate [\w ]+ test slot is |"
                                   r"^Both slots attach to this general PDF version ")),
    ("creative_requirement", re.compile(
        r"(\bmust\b|\brequires?\b|\bneeds\b|only if|cleared only|Reserve only|\bexcluded\b|\bcannot\b|Do not ship|"
        r"outside th|not approved for this|names the other market|only cleared render|only approved presentation|"
        r"reserved for the|is the version cleared|is cleared for|takes caption-only|is enough during|"
        r"Use the silent|accepts exactly|signed for the full|Use the general|Apply the limit to the footage)")),
)


def classify_limit_reason(reason: str) -> Tuple[str, Tuple[str, ...]]:
    """Return (family, captured numbers). Unknown wording is the plain cap family ``plain``."""
    for fam, pat in LIMIT_FAMILIES:
        m = pat.search(reason or "")
        if m:
            return fam, tuple(g for g in m.groups() if g and re.fullmatch(r"\d+(?:\.\d+)?", g))
    return "plain", ()


def word_int(tok: str) -> int:
    return _int(tok)
