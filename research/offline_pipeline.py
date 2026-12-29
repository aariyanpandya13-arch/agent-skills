"""End-to-end offline research pipeline for caller-supplied local data.

This orchestration layer only reads the local manifest/CSV contract and invokes
chronological walk-forward simulation. It deliberately has no broker, order,
network, persistence, or signal-generation integration.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .data_contract import load_research_data
from .models import Candidate, ResearchError
from .walk_forward import WalkForwardFold, run_walk_forward

_CONFIG_KEYS = {
    "folds", "candidates", "budget_gbp", "risk_fraction",
    "max_position_fraction", "trial_cap", "max_gap_days",
}


def _exact_object(value: Any, keys: set[str], label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ResearchError(f"offline pipeline: {label} must be an object")
    if any(not isinstance(key, str) for key in value):
        raise ResearchError(f"offline pipeline: {label} keys must be strings")
    missing = sorted(keys - value.keys())
    extra = sorted(value.keys() - keys)
    if missing or extra:
        pieces = []
        if missing:
            pieces.append("missing " + ", ".join(missing))
        if extra:
            pieces.append("unsupported " + ", ".join(extra))
        raise ResearchError(f"offline pipeline: {label}: {'; '.join(pieces)}")
    return value


def _to_candidate(value: Any, index: int) -> Candidate:
    item = _exact_object(value, {"lookback", "stop_fraction"}, f"candidates[{index}]")
    return Candidate(lookback=item["lookback"], stop_fraction=item["stop_fraction"])


def _to_fold(value: Any, index: int) -> WalkForwardFold:
    item = _exact_object(value, {"train_end", "test_start", "test_end"}, f"folds[{index}]")
    return WalkForwardFold(train_end=item["train_end"], test_start=item["test_start"],
                           test_end=item["test_end"])


def _candidate_json(candidate: Candidate) -> dict[str, Any]:
    return {
        "name": candidate.name,
        "lookback": candidate.lookback,
        "stop_fraction": float(candidate.stop_fraction),
    }


def run_offline_pipeline(manifest_path: str, *, config: Mapping[str, Any]) -> dict[str, Any]:
    """Load caller-supplied local files and return a JSON-serializable report.

    ``config`` is explicit and exact: folds use zero-based half-open boundaries;
    candidates are parameter tuples, not named companies or actionable trades.
    Errors from either underlying contract are intentionally propagated.
    """
    cfg = _exact_object(config, _CONFIG_KEYS, "config")
    folds_in = cfg["folds"]
    candidates_in = cfg["candidates"]
    if (not isinstance(folds_in, Sequence) or isinstance(folds_in, (str, bytes))
            or not folds_in):
        raise ResearchError("offline pipeline: folds must be a non-empty array")
    if (not isinstance(candidates_in, Sequence)
            or isinstance(candidates_in, (str, bytes)) or not candidates_in):
        raise ResearchError("offline pipeline: candidates must be a non-empty array")
    folds = tuple(_to_fold(item, ix) for ix, item in enumerate(folds_in))
    candidates = tuple(_to_candidate(item, ix) for ix, item in enumerate(candidates_in))

    loaded = load_research_data(manifest_path, max_gap_days=cfg["max_gap_days"])
    result = run_walk_forward(
        loaded.series,
        loaded.benchmark,
        folds=folds,
        candidates=candidates,
        budget_gbp=cfg["budget_gbp"],
        risk_fraction=cfg["risk_fraction"],
        max_position_fraction=cfg["max_position_fraction"],
        trial_cap=cfg["trial_cap"],
        max_gap_days=cfg["max_gap_days"],
    )

    first_series = next(iter(loaded.series.values()))
    fold_reports = []
    for fold in result.folds:
        fold_reports.append({
            "fold_number": fold.fold_number,
            "training_start": fold.training_start,
            "training_end": fold.training_end,
            "test_start": fold.test_start,
            "test_end": fold.test_end,
            "selected_parameters_for_research_only": _candidate_json(fold.selected),
            "candidate_training_scores": [
                {
                    "parameters": _candidate_json(score.candidate),
                    "training_return": score.training_return,
                    "selected_for_research_only": score.selected,
                }
                for score in fold.candidate_scores
            ],
            "test_return": fold.test_return,
            "test_benchmark_return": fold.test_benchmark_return,
            "test_excess_return": fold.test_excess_return,
            "test_final_equity_gbp": fold.test_final_equity_gbp,
        })

    # Convert tuple-valued loader assertions to ordinary JSON arrays.
    assertions = dict(loaded.assertions)
    assertions["asset_symbols"] = list(assertions["asset_symbols"])
    return {
        "schema_version": 1,
        "run_mode": "offline_research_only",
        "scope": "Historical simulation and parameter-selection summaries only; no trading signals, recommendations, or broker instructions.",
        "broker_accessed": False,
        "network_accessed": False,
        "orders_submitted": False,
        "data_source_assertions": {
            "manifest_metadata": assertions,
            "provenance_and_universe_are_caller_asserted_not_independently_verified": True,
            "local_input_contract": "manifest plus bounded local CSV files; no data is fetched",
        },
        "data_summary": {
            "asset_symbols": list(loaded.series),
            "benchmark_symbol": assertions["benchmark_symbol"],
            "bar_count_per_series": len(first_series),
            "aligned_start_date": first_series[0]["date"],
            "aligned_end_date": first_series[-1]["date"],
        },
        "configuration": {
            "folds": [
                {"train_end": fold.train_end, "test_start": fold.test_start,
                 "test_end": fold.test_end}
                for fold in folds
            ],
            "candidates": [_candidate_json(candidate) for candidate in candidates],
            "budget_gbp": result.budget_gbp,
            "risk_fraction": result.risk_fraction,
            "max_position_fraction": result.max_position_fraction,
            "trial_cap": result.trial_cap,
            "max_gap_days": cfg["max_gap_days"],
        },
        "walk_forward": {
            "performance_basis": "gross_idealized_no_costs",
            "transaction_costs_modelled": False,
            "final_untouched_holdout_enforced": False,
            "trial_cap_scope": "per_invocation_only_not_a_lifetime_or_statistical_limit",
            "continuous_portfolio_carry": False,
            "trials_run": result.trials_run,
            "fold_count": len(result.folds),
            "folds": fold_reports,
        },
        "caveats": [
            *result.caveats,
            "Manifest provenance, universe membership, adjustment conventions, and data accuracy are caller assertions; this pipeline does not independently verify them.",
            "Input history may be incomplete, stale, biased, synthetic, or incorrectly adjusted; no source quality or future representativeness is established.",
            "Fees, spread, slippage, FX, taxes, liquidity, and corporate-action effects are not fully validated by this orchestration; scores must not be treated as profitable expectations.",
            "Selected parameter tuples are walk-forward research outputs only, not company picks, trading signals, or instructions to act.",
        ],
    }
