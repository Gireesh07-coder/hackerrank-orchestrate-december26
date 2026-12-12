"""Read-only data layer.

All eight SQLite databases, the two request CSVs and the campaign briefs are
loaded once into immutable records and indexed in memory (the whole dataset is
a few thousand rows). SQLite files are opened with ``mode=ro`` URIs so the
kickoff inputs can never be modified.

``Dataset.from_rows`` builds the same structure from plain dicts so unit tests
can use small synthetic fixtures that are independent of the real data.
"""
from __future__ import annotations

import csv
import os
import re
import sqlite3
from collections import defaultdict
from typing import Dict, Iterable, List, Mapping, Optional, Sequence

from .records import (
    ABTestRow, Ad, AdLimit, Brief, DataError, Delivery, OutcomeReport, Request,
    Scope, SecondaryReport, VideoSegment, parse_date, parse_float,
)

DEFAULT_DATASET_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "dataset"))

TABLES = (
    "case_scopes", "ads", "delivery_report", "outcome_reports",
    "secondary_reports", "ad_limits", "ab_tests", "video_segment_metrics",
)


def _read_sqlite(path: str, table: str) -> List[dict]:
    if not os.path.exists(path):
        raise DataError(f"missing database {path}")
    uri = "file:" + os.path.abspath(path) + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        con.row_factory = sqlite3.Row
        return [dict(r) for r in con.execute(f'SELECT * FROM "{table}"')]
    finally:
        con.close()


def _opt_bool(v) -> Optional[bool]:
    return None if v is None else bool(v)


# --------------------------------------------------------------------------- row converters
def _scope(r: Mapping) -> Scope:
    return Scope(r["scope_id"], r.get("case_id"), r["country"], r.get("region"), r["audience"],
                 r["platform"], r["channel"], r.get("device"), r.get("os"), r.get("language"),
                 r.get("age_band"), _opt_bool(r.get("eligible")),
                 parse_float(r.get("max_spend_usd"), f"{r['scope_id']}.max_spend_usd", required=False))


def _ad(r: Mapping) -> Ad:
    return Ad(r["ad_id"], r["campaign_id"], r.get("ad_copy"), r.get("cta"), r.get("media_path") or "",
              r["ad_source"], r["brand"])


def _delivery(r: Mapping) -> Delivery:
    did = r["delivery_id"]
    return Delivery(did, r["scope_id"], parse_date(r["delivery_date"], f"{did}.delivery_date"),
                    int(r["impressions"]), int(r["clicks"]), r.get("interactions"), r.get("video_starts"),
                    float(r["spend_usd"]), r["ad_id"])


def _outcome(r: Mapping) -> OutcomeReport:
    rid = r["report_id"]
    return OutcomeReport(rid, r["delivery_id"], r["event"], r["stage"], r.get("count"),
                         parse_date(r["reported_on"], f"{rid}.reported_on"),
                         parse_date(r.get("settles_on"), f"{rid}.settles_on", required=False),
                         r.get("measurement_definition"))


def _secondary(r: Mapping) -> SecondaryReport:
    rid = r["report_id"]
    return SecondaryReport(rid, r["delivery_id"], r["metric"], r.get("numerator"), r.get("denominator"),
                           int(r["window_days"]), parse_date(r["reported_on"], f"{rid}.reported_on"),
                           parse_date(r.get("settles_on"), f"{rid}.settles_on", required=False))


def _limit(r: Mapping) -> AdLimit:
    lid = r["limit_id"]
    return AdLimit(lid, r["scope_id"], r["ad_id"],
                   parse_float(r.get("max_spend_usd"), f"{lid}.max_spend_usd", required=False),
                   r.get("remaining_capacity"),
                   parse_date(r["effective_on"], f"{lid}.effective_on"),
                   parse_date(r["reported_on"], f"{lid}.reported_on"), r["reason"])


def _abrow(r: Mapping) -> ABTestRow:
    return ABTestRow(r["comparison_id"], r["arm_id"], r["delivery_id"], r["assignment_method"],
                     r["changed_element"], r["held_fixed"],
                     parse_date(r["reported_on"], f"{r['comparison_id']}.reported_on"))


def _segment(r: Mapping) -> VideoSegment:
    sid = r["segment_report_id"]
    return VideoSegment(sid, r["delivery_id"], int(r["segment_start_ms"]), int(r["segment_end_ms"]),
                        int(r["playbacks_at_start"]), int(r["playbacks_at_end"]), r.get("cta_clicks"),
                        parse_date(r["reported_on"], f"{sid}.reported_on"))


_BRIEF_FIELDS = {
    "campaign_id": re.compile(r"\*\*Campaign ID\*\*\s*`(campaign_\d+)`"),
    "total": re.compile(r"\*\*Total budget\*\*\s*USD\s*([\d,.]+)"),
    "testing": re.compile(r"\*\*Testing allowance\*\*\s*Up to USD\s*([\d,.]+)"),
    "primary": re.compile(r"\*\*Primary metric\*\*\s*(.+)"),
    "qualifying": re.compile(r"\*\*Qualifying outcome\*\*\s*(.+)"),
    "deadline": re.compile(r"\*\*Decision deadline\*\*\s*(.+)"),
}


def parse_brief(path: str, root: Optional[str] = None) -> Brief:
    """Parse a campaign brief. ``Brief.path`` is stored relative to ``root`` (portable)."""
    with open(path, encoding="utf-8") as fh:
        body = fh.read()

    def grab(key):
        m = _BRIEF_FIELDS[key].search(body)
        return m.group(1).strip() if m else None

    cid = grab("campaign_id")
    if not cid:
        raise DataError(f"brief without campaign id: {path}")
    title = body.splitlines()[0].lstrip("# ").strip() if body else ""
    num = lambda s: float(s.replace(",", "")) if s else None  # noqa: E731
    rel = os.path.relpath(path, root).replace(os.sep, "/") if root else os.path.basename(path)
    return Brief(cid, os.path.splitext(os.path.basename(path))[0], title, rel,
                 num(grab("total")), num(grab("testing")), grab("primary"), grab("qualifying"),
                 grab("deadline"), body)


# --------------------------------------------------------------------------- dataset
class Dataset:
    """In-memory, read-only view of all inputs with lookup indexes."""

    def __init__(self, *, requests: Iterable[Request], scopes: Iterable[Scope], ads: Iterable[Ad],
                 deliveries: Iterable[Delivery], outcomes: Iterable[OutcomeReport],
                 secondaries: Iterable[SecondaryReport], limits: Iterable[AdLimit],
                 ab_rows: Iterable[ABTestRow], segments: Iterable[VideoSegment],
                 briefs: Iterable[Brief] = (), root: Optional[str] = None):
        self.root = root
        self.requests: Dict[str, Request] = self._unique(requests, "case_id")
        self.scopes: Dict[str, Scope] = self._unique(scopes, "scope_id")
        self.ads: Dict[str, Ad] = self._unique(ads, "ad_id")
        self.deliveries: Dict[str, Delivery] = self._unique(deliveries, "delivery_id")
        self.outcomes: Dict[str, OutcomeReport] = self._unique(outcomes, "report_id")
        self.secondaries: Dict[str, SecondaryReport] = self._unique(secondaries, "report_id")
        self.limits: Dict[str, AdLimit] = self._unique(limits, "limit_id")
        self.segments: Dict[str, VideoSegment] = self._unique(segments, "segment_report_id")
        self.ab_rows: List[ABTestRow] = sorted(ab_rows, key=lambda r: (r.comparison_id, r.arm_id, r.delivery_id))
        self.briefs: Dict[str, Brief] = self._unique(briefs, "campaign_id")

        self.scopes_by_case = self._group(self.scopes.values(), "case_id", "scope_id")
        self.deliveries_by_scope = self._group(self.deliveries.values(), "scope_id", "delivery_id")
        self.outcomes_by_delivery = self._group(self.outcomes.values(), "delivery_id", "report_id")
        self.secondaries_by_delivery = self._group(self.secondaries.values(), "delivery_id", "report_id")
        self.limits_by_scope = self._group(self.limits.values(), "scope_id", "limit_id")
        self.segments_by_delivery = self._group(self.segments.values(), "delivery_id", "segment_report_id")
        self.ads_by_campaign = self._group(self.ads.values(), "campaign_id", "ad_id")
        self.ab_rows_by_delivery = self._group(self.ab_rows, "delivery_id", "comparison_id")
        self.ab_rows_by_comparison = self._group(self.ab_rows, "comparison_id", "arm_id")

    # -- helpers
    @staticmethod
    def _unique(items, key) -> dict:
        out = {}
        for it in items:
            k = getattr(it, key)
            if k in out:
                raise DataError(f"duplicate {key} {k!r}")
            out[k] = it
        return dict(sorted(out.items(), key=lambda kv: _natural(kv[0])))

    @staticmethod
    def _group(items, key, order) -> Dict[str, list]:
        g = defaultdict(list)
        for it in items:
            g[getattr(it, key)].append(it)
        for v in g.values():
            v.sort(key=lambda x: _natural(getattr(x, order)))
        return dict(g)

    # -- constructors
    @classmethod
    def from_dir(cls, root: str = DEFAULT_DATASET_DIR) -> "Dataset":
        root = os.path.abspath(root)
        rows = {t: _read_sqlite(os.path.join(root, f"{t}.sqlite"), t) for t in TABLES}
        reqs: List[Request] = []
        for fname, is_sample in (("sample_marketing_requests.csv", True), ("marketing_requests.csv", False)):
            path = os.path.join(root, fname)
            if os.path.exists(path):
                with open(path, encoding="utf-8", newline="") as fh:
                    reqs.extend(Request.from_row(r, is_sample) for r in csv.DictReader(fh))
        bdir = os.path.join(root, "campaign_briefs")
        briefs = [parse_brief(os.path.join(bdir, f), root) for f in sorted(os.listdir(bdir)) if f.endswith(".md")] \
            if os.path.isdir(bdir) else []
        return cls._build(rows, reqs, briefs, root)

    @classmethod
    def from_rows(cls, rows: Mapping[str, Sequence[Mapping]], requests: Sequence[Mapping] = (),
                  briefs: Sequence[Brief] = ()) -> "Dataset":
        """Build from plain dicts (used by unit tests). Missing tables are empty."""
        full = {t: list(rows.get(t, ())) for t in TABLES}
        reqs = [Request.from_row(dict(r), bool(r.get("is_sample", False))) for r in requests]
        return cls._build(full, reqs, list(briefs), None)

    @classmethod
    def _build(cls, rows, reqs, briefs, root) -> "Dataset":
        return cls(
            requests=reqs,
            scopes=[_scope(r) for r in rows["case_scopes"]],
            ads=[_ad(r) for r in rows["ads"]],
            deliveries=[_delivery(r) for r in rows["delivery_report"]],
            outcomes=[_outcome(r) for r in rows["outcome_reports"]],
            secondaries=[_secondary(r) for r in rows["secondary_reports"]],
            limits=[_limit(r) for r in rows["ad_limits"]],
            ab_rows=[_abrow(r) for r in rows["ab_tests"]],
            segments=[_segment(r) for r in rows["video_segment_metrics"]],
            briefs=briefs, root=root,
        )

    # -- integrity
    def integrity_issues(self) -> List[str]:
        """Schema/referential problems that would make evidence ambiguous."""
        issues = []
        for d in self.deliveries.values():
            if d.scope_id not in self.scopes:
                issues.append(f"{d.delivery_id}: unknown scope {d.scope_id}")
            if d.ad_id not in self.ads:
                issues.append(f"{d.delivery_id}: unknown ad {d.ad_id}")
        for coll, name in ((self.outcomes, "outcome"), (self.secondaries, "secondary"), (self.segments, "segment")):
            for r in coll.values():
                if r.delivery_id not in self.deliveries:
                    issues.append(f"{name} {getattr(r, 'report_id', getattr(r, 'segment_report_id', '?'))}: unknown delivery {r.delivery_id}")
        for r in self.outcomes.values():
            if r.settles_on is not None and (r.count is not None or r.settles_on < r.reported_on):
                issues.append(f"{r.report_id}: settles_on inconsistent with count/reported_on")
            if r.stage not in ("funnel", "outcome"):
                issues.append(f"{r.report_id}: unknown stage {r.stage}")
        for r in self.secondaries.values():
            if r.settles_on is not None and (r.numerator is not None or r.settles_on < r.reported_on):
                issues.append(f"{r.report_id}: settles_on inconsistent with numerator/reported_on")
            if r.numerator is not None and (r.denominator is None or not 0 <= r.numerator <= r.denominator):
                issues.append(f"{r.report_id}: numerator outside 0..denominator")
        for lim in self.limits.values():
            if lim.max_spend_usd is None and lim.remaining_capacity is None:
                issues.append(f"{lim.limit_id}: neither spend nor capacity")
            if lim.reported_on > lim.effective_on:
                issues.append(f"{lim.limit_id}: reported after it took effect (back-dated)")
        for row in self.ab_rows:
            if row.delivery_id not in self.deliveries:
                issues.append(f"{row.comparison_id}/{row.arm_id}: unknown delivery {row.delivery_id}")
        for req in self.requests.values():
            if req.case_id not in self.scopes_by_case:
                issues.append(f"{req.case_id}: no case scopes")
            if self.briefs and req.campaign_id not in self.briefs:
                issues.append(f"{req.case_id}: no brief for {req.campaign_id}")
        for s in self.scopes.values():
            if s.case_id is None and (s.eligible is not None or s.max_spend_usd is not None):
                issues.append(f"{s.scope_id}: peer scope carries client eligibility/cap")
        return issues


_NAT = re.compile(r"(\d+)")


def _natural(s: str):
    """Natural sort key so delivery_9 < delivery_10 (stable, deterministic ordering)."""
    return [int(p) if p.isdigit() else p for p in _NAT.split(str(s))]
