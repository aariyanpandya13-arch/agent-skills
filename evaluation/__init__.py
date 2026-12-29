"""Offline descriptive metrics for supplied synthetic equity observations."""

from .metrics import (
    EvaluationCriteria,
    EvaluationError,
    EvaluationReport,
    Observation,
    Window,
    WindowMetrics,
    evaluate_equity_series,
)

__all__ = [
    "EvaluationCriteria",
    "EvaluationError",
    "EvaluationReport",
    "Observation",
    "Window",
    "WindowMetrics",
    "evaluate_equity_series",
]
