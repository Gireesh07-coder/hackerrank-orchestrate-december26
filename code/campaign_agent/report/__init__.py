"""P2 report layer. P2.1: deterministic decision metrics with evidence references.

Public interface:

* ``build_case_metrics(ev, cc)`` / ``compute_case_metrics(ds, case_id)`` -> ``CaseMetrics``
* ``validate_case_metrics(ds, cm)`` -> ``MetricValidationReport`` (independent recomputation)
* ``digest(cm)``, ``to_dict(cm)``, ``contract_entry(entry)``
"""
from .metric_types import (Basis, BookingProjection, CandidateMetrics, CaseMetrics, EvidenceRef, MetricStatus,
                           MetricValue, Rounding, SecondaryBound, SecondaryMetric, ValueState)
from .metric_validation import MetricValidationReport, validate_case_metrics
from .metrics import build_case_metrics, compute_case_metrics, contract_entry, digest, to_dict

__all__ = [
    "Basis", "BookingProjection", "CandidateMetrics", "CaseMetrics", "EvidenceRef", "MetricStatus", "MetricValue",
    "Rounding", "SecondaryBound", "SecondaryMetric", "ValueState", "MetricValidationReport",
    "validate_case_metrics", "build_case_metrics", "compute_case_metrics", "contract_entry", "digest", "to_dict",
]
