# Offline provider-to-holdout bridge

`research.provider_bridge` connects two caller-supplied Alpha Vantage daily JSON **byte fixtures** directly to the existing costed holdout in memory. It makes no files, network requests, broker/account calls, or orders. Start with `prepare_provider_holdout(...)`, then optionally pass its immutable result to `evaluate_prepared_holdout(...)`.

## Required inputs and assertions

- Supply raw asset and benchmark JSON bytes, distinct expected symbols, and a unit for each series (`GBP`, `GBX`, or `PRECONVERTED_GBP`). The existing strict importer checks response metadata symbols, rejects duplicate JSON keys, malformed/missing OHLC keys, invalid dates/prices, and stale gaps; this bridge additionally rejects case-insensitive asset/benchmark symbol collisions and any non-identical date calendars.
- `CallerAssertions` is required. All of `response_identity_checked`, `price_units_checked`, and `history_conventions_checked` must be literal `True`. These are **caller attestations only**; the bridge cannot verify the provider, instrument identity, quote currency, adjustment/corporate-action history, or accuracy. They are not provenance evidence.
- `GBP` is passed through; `GBX` is scaled by 100 into GBP by the existing importer. Other units (for example USD) are rejected. `PRECONVERTED_GBP` is allowed only with `external_gbp_conversion_checked=True`: this asserts that the caller already converted every OHLC price to GBP before supplying the bytes. No FX rate is fetched, inferred, or applied by this bridge.
- `CostedHoldoutConfig` is frozen and requires an explicit frozen `TradingCosts` value, candidate tuple, split indexes, risk settings, trial cap, and maximum date gap. The evaluator performs its own bounds, candidate, budget, risk, and cost validation. Costs are user assumptions, not measured broker or market costs.

## Output and limits

`PreparedHoldoutInput` exposes an immutable asset mapping and immutable benchmark sequence shaped for `run_costed_holdout`; it contains no claimed source provenance. `evaluate_prepared_holdout` runs the existing training-only selection and one configured holdout evaluation. Its index/date boundaries and outputs retain that evaluator's documented caveats. Validate/register the split and candidate grid before inspecting results; code cannot prevent holdout reuse or retuning.

This is offline historical research plumbing, not a signal, investment recommendation, profitability claim, or evidence of execution quality/readiness. Daily OHLC, corporate actions, dividends, liquidity, FX effects beyond a caller's prior conversion, taxes, and actual spreads/slippage are not fully modelled. Synthetic tests require only Python `unittest`; no credentials, network, or temporary files are used.
