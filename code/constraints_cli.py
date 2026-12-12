"""Inspect P1.2 constraint evaluation: one case as JSON, or coverage over all cases.

  python3 code/constraints_cli.py case_55
  python3 code/constraints_cli.py --all --summary [--scored-only]
  python3 code/constraints_cli.py --all --digest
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


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("case_id", nargs="?")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--digest", action="store_true")
    ap.add_argument("--scored-only", action="store_true")
    a = ap.parse_args(argv)
    ds = Dataset.from_dir()
    if not a.all:
        print(json.dumps(evaluate(ds, build_case_evidence(ds, a.case_id)).to_dict(), indent=2, sort_keys=True))
        return
    ids = sorted((c for c, r in ds.requests.items() if not (a.scored_only and r.is_sample)), key=_natural)
    results = {c: evaluate(ds, build_case_evidence(ds, c)) for c in ids}
    if a.digest:
        h = hashlib.sha256("".join(f"{c}:{results[c].digest()}\n" for c in ids).encode()).hexdigest()
        print(h)
    if a.summary:
        verdict, primary, constraint, case_level = (collections.Counter() for _ in range(4))
        for cc in results.values():
            for d in cc.decisions:
                verdict[d.verdict.value] += 1
                primary[d.primary_reason or "-"] += 1
                for r in d.results:
                    constraint[(r.constraint, r.outcome.value)] += 1
            for r in cc.case_results:
                case_level[(r.constraint, r.reason)] += 1
        print(f"cases={len(ids)} candidates={sum(verdict.values())} verdicts={dict(sorted(verdict.items()))}")
        print("primary reasons:")
        for k, n in primary.most_common():
            print(f"  {k:45s} {n}")
        print("constraint results (constraint, outcome):")
        for (k, o), n in sorted(constraint.items()):
            print(f"  {k:28s} {o:15s} {n}")
        print("case-level results:")
        for (k, r), n in sorted(case_level.items()):
            print(f"  {k:22s} {r:40s} {n}")


if __name__ == "__main__":
    main()
