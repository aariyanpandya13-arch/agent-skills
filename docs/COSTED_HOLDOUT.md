# Costed frozen-candidate holdout (offline research)

`research.costed_holdout.run_costed_holdout` adds one chronological selection-and-test pass to the offline research code. It is a standalone research evaluator; it does not call a broker, access accounts, use credentials, fetch data, or submit trades.

## Contract and use

The caller supplies already aligned OHLC bars, an aligned benchmark, a small candidate grid, and integer boundaries. The evaluator validates the complete data series with the existing research input validator, but **candidate scores and selection use only the training prefix**:

- Training bars are `[0, training_end)`; candidate strategies execute through `training_end - 1`.
- Holdout bars are `[holdout_start, holdout_end)`; the chosen candidate executes and is evaluated on that range exactly once within the call.
- `holdout_start >= training_end`, with at least two holdout bars. Any gap is allowed. The selected strategy's lookback can use historical bars before the holdout start, while its first holdout order is at the holdout bar's open using only earlier closes.
- Candidate ranking maximizes training **net** return after the same configured cost assumptions. Ties break by smaller lookback, then smaller stop fraction. The candidate grid is limited by the existing implementation trial-cap ceiling (20 by default, never above 20).
- Output reports training scores, selected candidate, training/holdout net returns, a costed buy-and-hold benchmark return, net excess return, explicit split dates, and holdout modeled costs.

Example (indexes are illustrative and should be registered before inspecting the holdout):

```python
from research.costed_holdout import TradingCosts, run_costed_holdout
from research.models import Candidate

result = run_costed_holdout(
    aligned_assets, aligned_benchmark,
    training_end=500, holdout_start=500, holdout_end=600,
    candidates=(Candidate(20, 0.05), Candidate(40, 0.08)),
    costs=TradingCosts(spread_bps=20, slippage_bps=10, commission_bps=5),
)
```

## Cost convention

All three inputs are nonnegative basis points and must be finite. `spread_bps` means the full quoted spread: half is applied adversely to each buy or sell. `slippage_bps` adds further adverse per-side price impact. `commission_bps` is a separate per-side charge on mid-price notional. A buy pays mid plus spread/slippage impact and commission; a sale receives mid less impact and commission. Stop triggers use observed OHLC mid-prices; the simulated stop sale then pays the configured costs. Any remaining holding is hypothetically liquidated at the final close with the same sell costs. The benchmark buys at first holdout open and sells at last holdout close with the same two-sided costs.

These are explicit **user-supplied assumptions only**. The module does not infer or claim realistic broker-specific spread, slippage, commission, currency conversion, or other execution estimates. There is no separate tax, dividend, borrowing, or market-impact model. All returns are deterministic scenario outputs, not forecasts. Position size limits the modeled loss at the configured stop, including modeled entry and exit costs; a gap through the stop, liquidity failure, or other execution shortfall can exceed the configured risk fraction. This is not a maximum-loss guarantee.

## Limits and safeguards

- Split boundaries, data alignment, date order, OHLC values, candidates, costs, budget, and risk/position settings are validated; malformed, overlapping, undersized, or out-of-range splits fail closed. The trial cap applies to one function call; it is not a persistent lifetime trial ledger and does not stop repeated calls or holdout reuse.
- Candidate scoring is coded before holdout evaluation and only runs through the training end. The holdout is not used to pick a winner or rerank the grid. Synthetic tests mutate only holdout prices and assert that the chosen candidate and training scores remain unchanged.
- A function call cannot force a user to preregister the split or stop them from inspecting results and retuning. This does **not** create an immutable/global holdout, prevent repeated holdout reuse, or establish statistical independence. Reuse makes it another tuning set.
- The strategy remains a simplified daily-OHLC, next-open momentum/stop simulation. Intraday ordering is unknown; liquidity, dynamic spreads, market impact beyond the supplied rates, taxes, FX, corporate actions/dividends, and survivorship bias are not comprehensively modelled.
- Tests use synthetic price series only. Neither synthetic nor historical output establishes profitability, an edge, protection, or readiness to trade. This component does not make any trading process operational.
