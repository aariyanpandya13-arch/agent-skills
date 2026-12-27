"""Synthetic offline research joined to review-only, fail-closed safety evidence.

This adapter runs the existing costed corporate-actions simulator on caller-
supplied synthetic bars. It never produces orders or operational decisions. Its
only filesystem access is reading the supported local operator-stop marker.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from operator_latch import OperatorLatch
from research.corporate_actions import CashDividend, Split
from research.costed_actions_simulation import run_costed_actions_simulation
from research.costed_holdout import TradingCosts
from safety.preflight_evidence import GATE_BINDINGS, assess_preflight


def run_synthetic_research_review(
    *,
    scenario_id: str,
    data_provenance: Mapping[str, Any],
    bars: Mapping[str, Sequence[Mapping[str, object]]],
    signals: Mapping[str, str | None],
    costs: TradingCosts,
    assessment_at: str,
    actions: Sequence[Split | CashDividend] = (),
    initial_cash_gbp: float = 500.0,
    operator_latch: OperatorLatch | None = None,
) -> dict[str, Any]:
    """Return a costed synthetic replay plus explicitly blocked safety review.

    The provenance flag is a required caller assertion, not independently
    verified. Missing preflight evidence is intentionally passed as missing;
    no positive gate claim is fabricated. A local stop, unreadable latch, or
    absent latch object prevents even the offline replay. A clear latch permits
    only historical/synthetic computation, never an action.
    """
    if not isinstance(scenario_id, str) or not scenario_id.strip():
        raise ValueError("scenario_id must be non-empty text")
    if not isinstance(data_provenance, Mapping):
        raise ValueError("data_provenance must be a mapping")
    required_provenance = {"source", "dataset_ref", "synthetic_only"}
    if set(data_provenance) != required_provenance:
        raise ValueError("data_provenance must contain exactly source, dataset_ref, synthetic_only")
    for key in ("source", "dataset_ref"):
        if not isinstance(data_provenance[key], str) or not data_provenance[key].strip():
            raise ValueError(f"data_provenance.{key} must be non-empty text")
    if data_provenance["synthetic_only"] is not True:
        raise ValueError("only explicitly synthetic scenarios are accepted")

    # These are review-context labels only. The shared preflight evaluator
    # checks missing evidence and unverified claims without reading accounts.
    synthetic_binding = f"synthetic-only:{scenario_id.strip()}"
    expected_bindings = {
        key: synthetic_binding
        for required_keys in GATE_BINDINGS.values()
        for key in required_keys
    }
    preflight = assess_preflight(
        None,
        assessment_id=synthetic_binding,
        as_of=assessment_at,
        expected_bindings=expected_bindings,
    )
    risk_gate = next(row for row in preflight["gates"] if row["gate"] == "position_protection")
    risk_status = {
        "status": "missing_unverified" if risk_gate["status"] == "missing" else "unverified_blocked",
        "gate_status": risk_gate["status"],
        "verified": False,
        "blocks_action": True,
        "reason": "No independently verified risk/position evidence is supplied by this offline research adapter.",
    }

    if operator_latch is None:
        stop_state = "not_supplied"
        stop_active = True
    else:
        try:
            # Do not call methods on a caller-injected duck type or subclass:
            # its must_stop() could perform arbitrary work (including I/O).
            # Rebuild a clean local latch from the standard Path stored on the
            # exact supported type, then invoke the class implementation.
            if type(operator_latch) is not OperatorLatch:
                raise TypeError("unsupported operator latch type")
            directory = vars(operator_latch).get("directory")
            if type(directory) is not type(Path()):
                raise TypeError("operator latch directory is not a plain local path")
            trusted_latch = OperatorLatch(directory)
            stop_active = OperatorLatch.must_stop(trusted_latch)
            if type(stop_active) is not bool:
                raise TypeError("operator latch result is not a plain boolean")
            stop_state = "latched" if stop_active else "clear"
        except Exception:
            stop_active = True
            stop_state = "unreadable_stop_required"

    simulation = None
    simulation_status = "blocked_by_operator_stop" if stop_active else "completed_research_only"
    if not stop_active:
        replay = run_costed_actions_simulation(
            bars, signals, actions, costs=costs, initial_cash_gbp=initial_cash_gbp,
        )
        dates = [point.date for point in replay.equity_curve]
        simulation = {
            "asset_symbols": list(bars),
            "history": {
                "start_date": dates[0],
                "end_date": dates[-1],
                "sessions": len(dates),
                "dates": dates,
            },
            "simulated_trades": [
                {
                    "date": trade.date,
                    "symbol": trade.symbol,
                    "side": trade.side,
                    "quantity": trade.quantity,
                    "reference_open_gbp": trade.reference_open_gbp,
                    "reference_notional_gbp": trade.reference_notional_gbp,
                    "impact_cost_gbp": trade.impact_cost_gbp,
                    "commission_gbp": trade.commission_gbp,
                }
                for trade in replay.trades
            ],
            "cost_assumptions_bps": {
                "spread": replay.costs.spread_bps,
                "slippage": replay.costs.slippage_bps,
                "commission": replay.costs.commission_bps,
            },
            "corporate_actions_count": len(replay.actions),
            "corporate_action_types": [type(action).__name__ for action in replay.actions],
            "initial_cash_gbp": replay.initial_cash_gbp,
            "ending_equity_gbp": replay.ending_equity_gbp,
            "net_return": replay.net_return,
            "impact_cost_gbp": replay.impact_cost_gbp,
            "commission_gbp": replay.commission_gbp,
            "dividends_entitled_gbp": replay.dividends_entitled_gbp,
            "dividends_paid_gbp": replay.dividends_paid_gbp,
            "ending_receivable_gbp": replay.ending_receivable_gbp,
            "caveats": list(replay.caveats),
        }

    return {
        "schema_version": 1,
        "run_mode": "synthetic_offline_research_review_only",
        "scenario_id": scenario_id.strip(),
        "scope": "Costed hypothetical replay only; no signal recommendation or operational decision.",
        "data_provenance": {
            "caller_assertions": dict(data_provenance),
            "independently_verified": False,
            "source_quality_established": False,
        },
        "history_status": "structure_checked_source_unverified" if simulation is not None else "not_run_operator_stop",
        "simulation_status": simulation_status,
        "simulation": simulation,
        "safety": {
            "preflight": preflight,
            "risk_status": risk_status,
            "operator_stop": {
                "state": stop_state,
                "stop_required": stop_active,
                "note": "The local latch is a veto for cooperating local code, not broker control or authorization.",
            },
            "actionable": False,
            "orders_allowed": False,
            "trading_enabled": False,
        },
        "unknowns": [
            "Synthetic-only provenance is a caller assertion and is not authenticated by this adapter.",
            "No account, live risk state, broker snapshot, external source, or runtime/plugin isolation is checked.",
            "Modelled open fills and supplied transaction costs are assumptions, not executable prices or complete real-world costs.",
            "Caller-supplied bars, signals, corporate actions, completeness, currency, and future-data handling are not independently verified.",
            "Preflight evidence is absent; its gates are missing, risk status is unverified, and any action remains fail-closed.",
        ],
        "explicit_nonactionable_notice": "Research report only. This function does not create, transmit, or authorize orders.",
    }
