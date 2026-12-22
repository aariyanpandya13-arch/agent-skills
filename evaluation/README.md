# Offline synthetic equity evaluation extension

This isolated package computes descriptive metrics for **already-existing, manually supplied synthetic end-of-period equity observations**. It is not a backtest, trading strategy, strategy selector, or evidence of an edge. It has no market/broker/network access, no execution or fill model, and no training process. No live-trading permission is produced.

## Inputs and conventions

- Each strategy and benchmark observation is `Observation(timestamp, equity)`. Equity must be a finite, positive `Decimal`; timestamps must be strictly increasing and explicitly UTC. Both series must have identical timestamps and an observation at every point. Missing or malformed values are rejected.
- Supply three non-overlapping, chronologically ordered inclusive `Window`s named `training`, `validation`, and `holdout`. Each requires at least two observations, and every supplied observation must belong to exactly one window. The evaluator reports each slice separately and evaluates optional criteria only on holdout. It does not fit, select, tune, or update anything from any slice.
- `costs_per_interval` is optional and defaults to no costs (not to estimated costs). If present, it must contain one finite nonnegative `Decimal` per adjacent pair in the full observation sequence. Within-window costs are deducted once at the interval end from that window’s recursively compounded net-equity path. Each window begins from its first supplied gross value. Costs on intervals crossing window boundaries must be zero; nonzero values are rejected. Boundary interval returns are excluded. Gross inputs must be before the specified costs, or costs would be counted twice; the evaluator cannot verify that assumption.
- Annualized gross and net returns are omitted (`None`) unless the caller explicitly provides a positive integer `periods_per_year` and observations in that window are exactly equally spaced. The value is based only on that caller-documented observation cadence; cadence is never inferred. Irregular windows do not get annualized.
- `max_gap` is optional. When configured, larger gaps are rejected as potentially stale/missing data. Without an external expected schedule, the evaluator cannot know whether an apparently regular point was silently omitted.
- `EvaluationCriteria` thresholds are all optional and default to unset. No default acceptance threshold is selected for the user. With no thresholds, status is `not_evaluated`; configured thresholds result only in `criteria_met` or `criteria_not_met` against holdout. Neither status authorizes trading or establishes profitability.

## Metrics and limitations

Per window: total gross return, net return, benchmark return, net excess return, gross and net peak-to-trough maximum drawdown, explicit cost total, and conditionally annualized net return. These are arithmetic summaries of supplied values only. Cost amounts, their timing, benchmark suitability, currency consistency, period completeness, and holdout non-inspection are caller responsibilities. The report explicitly marks holdout selection as `not_verifiable_from_supplied_series`; missing-market-data detection and protection from cherry-picking require external provenance and a predeclared schedule. No fills, spread, slippage, taxes, FX, corporate actions, liquidity, survivorship effects, or operational safety are assessed.

## Tests

From `/tmp/bot-next4`, run `python -m unittest discover -s tests -v` (stdlib only).
