"""P0 command line: reconstruct and audit historical evidence (no allocation).

Examples (from the repository root):
  python3 code/evidence_cli.py case_01                # JSON evidence for one case
  python3 code/evidence_cli.py --all --check          # invariant audit over every case
  python3 code/evidence_cli.py --all --digest         # deterministic SHA-256 of all evidence
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from campaign_agent.dataset import DEFAULT_DATASET_DIR, Dataset  # noqa: E402
from campaign_agent.evidence import build_case_evidence  # noqa: E402
from campaign_agent.invariants import check_case_evidence  # noqa: E402


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cases", nargs="*", help="case IDs")
    p.add_argument("--all", action="store_true", help="every sample and scored case")
    p.add_argument("--dataset", default=DEFAULT_DATASET_DIR)
    p.add_argument("--check", action="store_true", help="run evidence invariants and print a summary")
    p.add_argument("--digest", action="store_true", help="print SHA-256 over the canonical JSON evidence")
    a = p.parse_args(argv)

    ds = Dataset.from_dir(a.dataset)
    issues = ds.integrity_issues()
    case_ids = list(ds.requests) if a.all else a.cases
    if not case_ids:
        p.error("give case IDs or --all")

    if a.check or a.digest:
        h = hashlib.sha256()
        violations = []
        for cid in case_ids:
            ev = build_case_evidence(ds, cid)
            if a.check:
                violations.extend(check_case_evidence(ev))
            h.update(json.dumps(ev.to_dict(), sort_keys=True, separators=(",", ":")).encode())
        print(json.dumps({"cases": len(case_ids), "integrity_issues": len(issues),
                          "invariant_violations": len(violations), "sha256": h.hexdigest(),
                          "examples": (issues + violations)[:10]}, indent=1))
        return 1 if (issues or violations) else 0

    out = {cid: build_case_evidence(ds, cid).to_dict() for cid in case_ids}
    json.dump(out if len(out) > 1 else out[case_ids[0]], sys.stdout, indent=1, sort_keys=True, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:  # e.g. piped into `head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)
