"""P2 report layer. P2.1: deterministic decision metrics with evidence references.

Public interface:

* ``build_case_metrics(ev, cc)`` / ``compute_case_metrics(ds, case_id)`` -> ``CaseMetrics``
* ``validate_case_metrics(ds, cm)`` -> ``MetricValidationReport`` (independent recomputation)
* ``digest(cm)``, ``to_dict(cm)``, ``contract_entry(entry)``

P2.2: analyzed A/B comparisons (``comparisons``):

* ``build_case_comparisons(ev, cc, cm)`` / ``compute_case_comparisons(ds, case_id)`` -> ``CaseComparisons``
* ``validate_case_comparisons(ds, cc, cases)`` -> ``ComparisonValidationReport``
* ``comparisons_digest(cases)``, ``comparisons_to_dict(cases)``, ``comparison_contract_entry(analysis)``
"""
from .metric_types import (Basis, BookingProjection, CandidateMetrics, CaseMetrics, EvidenceRef, MetricStatus,
                           MetricValue, Rounding, SecondaryBound, SecondaryMetric, ValueState)
from .metric_validation import MetricValidationReport, validate_case_metrics
from .metrics import build_case_metrics, compute_case_metrics, contract_entry, digest, to_dict
from .comparison_types import ArmResult, CaseComparisons, ComparisonAnalysis
from .comparison_validation import ComparisonValidationReport, validate_case_comparisons
from .comparisons import (build_case_comparisons, comparisons_digest, comparisons_to_dict,
                          compute_case_comparisons)
from .comparisons import contract_entry as comparison_contract_entry

__all__ = [
    "Basis", "BookingProjection", "CandidateMetrics", "CaseMetrics", "EvidenceRef", "MetricStatus", "MetricValue",
    "Rounding", "SecondaryBound", "SecondaryMetric", "ValueState", "MetricValidationReport",
    "validate_case_metrics", "build_case_metrics", "compute_case_metrics", "contract_entry", "digest", "to_dict",
    "ArmResult", "CaseComparisons", "ComparisonAnalysis", "ComparisonValidationReport", "validate_case_comparisons",
    "build_case_comparisons", "comparisons_digest", "comparisons_to_dict", "compute_case_comparisons",
    "comparison_contract_entry",
]
