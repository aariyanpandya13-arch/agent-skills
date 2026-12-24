# Offline research pipeline

`research.offline_pipeline.run_offline_pipeline(manifest_path, config=...)` is a local-only orchestration entry point. It composes `research.data_contract.load_research_data` with `research.walk_forward.run_walk_forward`. It does not fetch data, import broker/order clients, connect to accounts, submit orders, or emit trade instructions.

## Required caller configuration

The configuration object has exactly these keys; missing or additional keys are rejected:

```python
config = {
    "folds": [
        {"train_end": 120, "test_start": 120, "test_end": 150},
        {"train_end": 150, "test_start": 150, "test_end": 180},
    ],
    "candidates": [
        {"lookback": 10, "stop_fraction": 0.05},
        {"lookback": 20, "stop_fraction": 0.08},
    ],
    "budget_gbp": 1000.0,
    "risk_fraction": 0.01,
    "max_position_fraction": 0.25,
    "trial_cap": 4,
    "max_gap_days": 5,
}
```

All fold boundaries are zero-based half-open indexes into the aligned CSV bars. `train_end` and `test_start` define the training/evaluation boundary; the walk-forward validator enforces lookback/history sufficiency, forward chronological order, non-overlapping test intervals, and the candidate-trial cap. Candidate entries are simulator parameters (`lookback`, `stop_fraction`), not companies. The candidate's selected status means only that it ranked highest on that fold's historical training window.

The manifest schema, OHLC CSV format, supported GBP price/corporate-action declarations, local-file boundary, and validation limits are defined in [RESEARCH_DATA_CONTRACT.md](RESEARCH_DATA_CONTRACT.md). All series must have aligned dates. Errors from either input validation or simulation are surfaced to the caller; there is no fallback result.

## Report contents and interpretation

The return value is JSON-serializable and includes the manifest's provenance/universe assertions, asset and benchmark identifiers, data bounds, caller configuration, and every walk-forward fold with all candidate training scores and test/benchmark metrics. `broker_accessed`, `network_accessed`, and `orders_submitted` are false, and the report states its non-actionable research scope. `selected_parameters_for_research_only` is a model-selection record; it is not a stock pick or trading signal.

Manifest provenance, universe membership, price adjustment conventions, and data accuracy are not independently authenticated. The report carries this limitation explicitly. The loader's local checks establish format and structural consistency only, not data truth, full corporate-action correctness, or suitability.

## Important limitations

This pipeline is not an operational control, safety approval, or readiness-to-trade check. It does not model or verify complete fees, bid/ask spread, slippage, FX, taxes, liquidity, survivorship bias, or future representativeness. The underlying simulator documents idealized next-open and OHLC stop fills and resets the simulated budget for each training/test run; these results are not profitability evidence or forecasts. Do not retune candidates against the reported test results and treat every score as an offline historical simulation only.

No credentials, account data, broker endpoint, remote service, or external network is used or needed by this pipeline.
