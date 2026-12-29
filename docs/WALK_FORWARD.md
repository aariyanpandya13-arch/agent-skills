# Offline walk-forward research

`research.walk_forward.run_walk_forward` is an offline selection/evaluation
component over the repository's validated, date-aligned OHLC asset and
benchmark inputs. It is a research utility only: it has no broker, credentials,
network-data, order-submission, or persistence interface.

## Explicit split contract

Callers provide `WalkForwardFold(train_end, test_start, test_end)` boundaries as
zero-based, half-open indexes into each aligned series. Training uses `[0,
train_end)` and evaluation uses `[test_start, test_end)`. The module rejects
splits with less than the largest candidate lookback plus adequate simulation
history, test periods shorter than two bars, out-of-range or non-integer
boundaries, and folds that do not progress chronologically. The training end
must be no later than the test start. No split is inferred from the last bars
and no reported test result is used to select that same fold's candidate.

Each fold fits all supplied candidates on its expanding training history,
returns every score, and evaluates the selected candidate only on that fold's
later test period. The next fold may use observations from already completed
prior test periods as training data, as would be known by that later date. Every
candidate score and test evaluation starts a fresh simulated budget; this is
not a continuous portfolio or compounding walk-forward account.

Selection maximizes simulated training return. Exact ties resolve
lexicographically by smaller lookback, then smaller stop fraction. Candidates
must be valid and unique. The entire invocation is bounded by
`candidate_count * fold_count <= trial_cap`; `trial_cap` can be at most 20,
the existing research module's implementation ceiling. This is only a software
compute bound—not a statistically justified multiple-testing correction,
financial risk threshold, or user-approved limit.

## Parameters and assumptions

The caller explicitly supplies the candidate grid, folds, and may supply
`budget_gbp` (inherited research default), `risk_fraction` (default 0.5%, constrained to at
most 2%), and `max_position_fraction` (default 20% of available equity,
constrained to at most 100%). These feed the existing deterministic
`research.simulation._simulate` utility, including its long-only momentum leader
and stop behavior. The benchmark is reported as open-to-final-close return for
each evaluation interval; it does not affect selection.

## Limits

The simulator assumes GBP-compatible prices, uses preceding completed closes
and next-bar opens, and idealizes stop fills using daily OHLC. It omits fees,
spread, slippage, FX, tax, corporate actions, liquidity constraints, delisted
assets, and survivorship effects. Inputs may be synthetic; results are not
performance evidence and make no profitability or protection claim. Repeated
human experimentation or changing candidate grids can still overfit despite
chronological folds. Keep any final holdout separate and do not retune on its
results. Nothing here establishes broker integration, execution controls,
account suitability, or readiness for autonomous or live trading; no threshold
for such use has been approved by the user.
