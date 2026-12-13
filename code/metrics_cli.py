"""P2.1 decision metrics (read-only): one case as JSON, or a coverage summary over all cases.

  python3 code/metrics_cli.py case_01
  python3 code/metrics_cli.py case_01 --contract     # entries in decision_metrics_json key names (a view only)
  python3 code/metrics_cli.py --all --summary [--scored-only]
  python3 code/metrics_cli.py --all --digest
Every case is independently validated. No output.csv is written.
"""
import argparse
import collections
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from campaign_agent.dataset import Dataset, _natural  # noqa: E402
from campaign_agent.report import (MetricStatus, compute_case_metrics, contract_entry, digest, to_dict,  # noqa: E402
                                   validate_case_metrics)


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
        cm = compute_case_metrics(ds, a.case_id)
        rep = validate_case_metrics(ds, cm)
        body = [contract_entry(e) for e in cm.entries] if a.contract else to_dict(cm)
        print(json.dumps({"metrics": body, "digest": digest(cm),
                          "validation": {"ok": rep.ok, "checks": rep.checks, "errors": list(rep.errors)}},
                         indent=2, sort_keys=True, default=str))
        return
    ids = sorted((c for c, r in ds.requests.items() if not (a.scored_only and r.is_sample)), key=_natural)
    cms = {c: compute_case_metrics(ds, c) for c in ids}
    run_digest = hashlib.sha256("".join(f"{c}:{digest(cms[c])}\n" for c in ids).encode()).hexdigest()
    if a.digest:
        print(run_digest)
    if a.summary:
        by_metric, statuses, reasons, proj, failures = (collections.Counter() for _ in range(5))
        checks = entries = 0
        for c, cm in cms.items():
            rep = validate_case_metrics(ds, cm)
            checks += rep.checks
            if not rep.ok:
                failures[c] = len(rep.errors)
            for e in cm.entries:
                entries += 1
                tagged = [("primary:" + e.primary.name, e.primary), ("secondary", e.secondary.rate)]
                tagged += [("auxiliary:" + m.name, m) for m in e.historical if m is not e.primary]
                for key, m in tagged:
                    by_metric[key] += 1
                    statuses[(key, m.status.value)] += 1
                    if m.status in (MetricStatus.PENDING, MetricStatus.UNAVAILABLE):
                        reasons[(key, m.status.value, m.reason)] += 1
                for p in e.projections:
                    proj[("projected_outcomes", p.outcomes.status.value)] += 1
                    if p.net_value is not None:
                        proj[("projected_net_value", p.net_value.status.value)] += 1
                if e.secondary.bound is not None:
                    proj[("secondary_worst_case_bound", e.secondary.bound.worst.status.value)] += 1
                for name, s in e.other_secondary:
                    statuses[("other_secondary:" + name, s.rate.status.value)] += 1
        print(f"cases={len(ids)} candidates_evaluated={entries}")
        print("metrics_by_type=" + json.dumps(dict(sorted(by_metric.items()))))
        print("status_by_metric=" + json.dumps({f"{k} {s}": n for (k, s), n in sorted(statuses.items())}))
        print("pending_and_unavailable=" + json.dumps({f"{k} {s} {r}": n for (k, s, r), n in sorted(reasons.items())}))
        print("projections=" + json.dumps({f"{k} {s}": n for (k, s), n in sorted(proj.items())}))
        print(f"validation_checks={checks} validation_failures={sum(failures.values())} "
              f"failing_cases={sorted(failures, key=_natural)}")
        print(f"digest={run_digest}")


if __name__ == "__main__":
    main()
