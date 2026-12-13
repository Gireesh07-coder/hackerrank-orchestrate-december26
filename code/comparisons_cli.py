"""P2.2 analyzed A/B comparisons (read-only): one case as JSON, or a summary over all cases.

  python3 code/comparisons_cli.py case_32
  python3 code/comparisons_cli.py case_32 --contract   # entries in comparisons_json key names (a view only)
  python3 code/comparisons_cli.py --all --summary [--scored-only]
  python3 code/comparisons_cli.py --all --digest
Every case is independently validated. No output.csv is written; no proposed tests are produced (P2.4).
"""
import argparse
import collections
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from campaign_agent.allocation.constraints import evaluate  # noqa: E402
from campaign_agent.dataset import Dataset, _natural  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402
from campaign_agent.report import (build_case_comparisons, build_case_metrics, comparison_contract_entry,  # noqa: E402
                                   comparisons_digest, comparisons_to_dict, validate_case_comparisons)


def _run(ds, c):
    ev = build_case_evidence(ds, c)
    cc = evaluate(ds, ev)
    cs = build_case_comparisons(ev, cc, build_case_metrics(ev, cc))
    return cs, validate_case_comparisons(ds, cc, cs)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("case_id", nargs="?")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--digest", action="store_true")
    ap.add_argument("--contract", action="store_true")
    ap.add_argument("--scored-only", action="store_true")
    a = ap.parse_args(argv)
    if not a.all and not a.case_id:
        ap.error("give a case_id or --all")
    ds = Dataset.from_dir()
    if not a.all:
        cs, rep = _run(ds, a.case_id)
        body = [comparison_contract_entry(x) for x in cs.analyses] if a.contract else comparisons_to_dict(cs)
        print(json.dumps({"comparisons": body, "digest": comparisons_digest(cs),
                          "validation": {"ok": rep.ok, "checks": rep.checks, "errors": list(rep.errors)}},
                         indent=2, sort_keys=True, default=str))
        return
    ids = sorted((c for c, r in ds.requests.items() if not (a.scored_only and r.is_sample)), key=_natural)
    runs = {c: _run(ds, c) for c in ids}
    run_digest = hashlib.sha256("".join(f"{c}:{comparisons_digest(runs[c][0])}\n" for c in ids).encode()).hexdigest()
    if a.digest:
        print(run_digest)
    if a.summary:
        grades, levels, orient, cautions, diffs, checks_failed = (collections.Counter() for _ in range(6))
        pending, unparsed, failures = [], [], {}
        n_checks = with_cmp = 0
        for c, (cs, rep) in runs.items():
            n_checks += rep.checks
            if not rep.ok:
                failures[c] = len(rep.errors)
            with_cmp += bool(cs.analyses)
            for x in cs.analyses:
                grades[x.grade] += 1
                levels[(x.grade, x.claim_level)] += 1
                orient[x.orientation] += 1
                for k in x.cautions:
                    cautions[k.split(":")[1]] += 1
                for ch in x.checks:
                    if ch.result != "pass":
                        checks_failed[(ch.name, ch.result)] += 1
                for d in x.differences:
                    diffs[(d.name, d.status.value)] += 1
                if any("pending" in u for u in x.unavailable_conclusions):
                    pending.append(c)
                if x.unparsed_change_text or not x.held_fixed:
                    unparsed.append(c)
        print(f"cases={len(ids)} cases_with_comparison={with_cmp} analyzed={sum(grades.values())} "
              f"hidden_after_cutoff={sum(cs.hidden_after_cutoff for cs, _ in runs.values())}")
        print("grades=" + json.dumps(dict(sorted(grades.items()))))
        print("claim_levels=" + json.dumps({f"{g} {l}": n for (g, l), n in sorted(levels.items())}))
        print("orientation=" + json.dumps(dict(orient)))
        print("non_passing_checks=" + json.dumps({f"{k} {r}": n for (k, r), n in sorted(checks_failed.items())}))
        print("differences=" + json.dumps({f"{k} {s}": n for (k, s), n in sorted(diffs.items())}))
        print("small_sample_cautions=" + json.dumps(dict(cautions)))
        print(f"comparisons_with_pending_results={len(pending)} unparsed_text_or_held_fixed={sorted(unparsed, key=_natural)}")
        print(f"validation_checks={n_checks} validation_failures={sum(failures.values())} "
              f"failing_cases={sorted(failures, key=_natural)}")
        print(f"digest={run_digest}")


if __name__ == "__main__":
    main()
