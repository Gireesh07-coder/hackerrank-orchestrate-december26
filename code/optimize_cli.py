"""Run the P1.3 optimizer (and independent verifier): one case as JSON, or a summary over all cases.

  python3 code/optimize_cli.py case_54
  python3 code/optimize_cli.py --all --summary [--scored-only]
  python3 code/optimize_cli.py --all --digest
No output.csv is written.
"""
import argparse
import collections
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from campaign_agent.allocation.constraints import evaluate  # noqa: E402
from campaign_agent.allocation.optimizer import optimize  # noqa: E402
from campaign_agent.allocation.verify import verify  # noqa: E402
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
        cc = evaluate(ds, build_case_evidence(ds, a.case_id))
        res = optimize(cc)
        rep = verify(cc, res)
        print(json.dumps({"result": res.to_dict(), "verification": {"ok": rep.ok, "errors": list(rep.errors)}},
                         indent=2, sort_keys=True, default=str))
        return
    ids = sorted((c for c, r in ds.requests.items() if not (a.scored_only and r.is_sample)), key=_natural)
    out = {}
    for c in ids:
        cc = evaluate(ds, build_case_evidence(ds, c))
        out[c] = (optimize(cc), cc)
    if a.digest:
        print(hashlib.sha256("".join(f"{c}:{out[c][0].digest()}\n" for c in ids).encode()).hexdigest())
    if a.summary:
        status, ledger, unalloc, nalloc, fails = (collections.Counter() for _ in range(5))
        for c, (r, cc) in out.items():
            status[(r.status.value, r.proof)] += 1
            nalloc[len(r.allocations)] += 1
            unalloc["none" if r.unallocated_usd == 0 else ("all" if r.allocated_usd == 0 else "partial")] += 1
            for e in r.ledger:
                ledger[e.status] += 1
            if not verify(cc, r).ok:
                fails[c] += 1
        print(f"cases={len(ids)} status={dict(status)}")
        print(f"verification_failures={sum(fails.values())}")
        print(f"allocations_per_case={dict(sorted(nalloc.items()))} unallocated={dict(unalloc)}")
        print(f"ledger={dict(ledger.most_common())}")


if __name__ == "__main__":
    main()
