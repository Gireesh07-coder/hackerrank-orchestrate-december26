"""Inspect P1.1 allocation candidates (read-only; writes nothing).

  python3 code/candidates_cli.py case_01            # one case as JSON
  python3 code/candidates_cli.py --all --summary    # counts over every case
  python3 code/candidates_cli.py --all --digest     # deterministic fingerprint
"""
import argparse
import collections
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from campaign_agent.allocation.candidates import build_candidates  # noqa: E402
from campaign_agent.dataset import DEFAULT_DATASET_DIR, Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("case_id", nargs="?")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--digest", action="store_true")
    ap.add_argument("--scored-only", action="store_true")
    ap.add_argument("--dataset", default=DEFAULT_DATASET_DIR)
    a = ap.parse_args(argv)
    ds = Dataset.from_dir(a.dataset)
    if not a.all:
        if not a.case_id:
            ap.error("give a case_id or --all")
        print(json.dumps(build_candidates(build_case_evidence(ds, a.case_id)).to_dict(), indent=1))
        return 0
    ids = [c for c, r in ds.requests.items() if not (a.scored_only and r.is_sample)]
    sets = [build_candidates(build_case_evidence(ds, c)) for c in ids]
    if a.digest:
        h = hashlib.sha256()
        for s in sets:
            h.update(s.case_id.encode() + b"\0" + s.digest().encode() + b"\n")
        print(json.dumps({"cases": len(sets), "sha256": h.hexdigest()}, indent=1))
    if a.summary or not a.digest:
        cands = [c for s in sets for c in s.candidates]
        per_case = collections.Counter(len(s.candidates) for s in sets)
        print(json.dumps({
            "cases": len(sets),
            "candidates": len(cands),
            "excluded_pairs": dict(collections.Counter(e.reason for s in sets for e in s.excluded)),
            "candidates_per_case": dict(sorted(per_case.items())),
            "outcome_state": dict(collections.Counter(c.outcome.state.value for c in cands)),
            "secondary_state": dict(collections.Counter(c.secondary.state.value for c in cands)),
            "pooled": sum(c.pooled for c in cands),
            "non_comparable": sum(not c.comparable for c in cands),
            "flags": dict(sorted(collections.Counter(f for c in cands for f in c.flags).items())),
        }, indent=1))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        sys.exit(0)
