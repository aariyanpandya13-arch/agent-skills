# Synthetic corporate-action replay (GBP only)

`research.corporate_actions` and `research.costed_actions_simulation` provide a separate, offline accounting harness for deterministic **synthetic** scenarios. They are intentionally not wired into `run_costed_holdout`: that evaluator's existing inputs do not express an explicit raw-price/action convention or action-aware position ledger, so silently mixing its adjusted/unknown price convention with action events would be mathematically unsafe. This work does not test or validate the existing bot or any actual strategy.

## Contract

```python
from research.corporate_actions import CashDividend, Split
from research.costed_actions_simulation import run_costed_actions_simulation
from research.costed_holdout import TradingCosts

result = run_costed_actions_simulation(
    {"SYN": synthetic_gbp_ohlc},
    signals={"2024-01-02": "SYN", "2024-01-08": None},
    actions=(
        Split("SYN", "2024-01-05", 2.0),
        CashDividend("SYN", "2024-01-10", "2024-01-24", 0.25),
    ),
    costs=TradingCosts(spread_bps=20, slippage_bps=10, commission_bps=5),
)
```

The dates and values above are illustrative only. The caller supplies all OHLC, signals, action records, and assumptions locally; there is no fetch, broker, account, or order connection. `currency` defaults to GBP and any other currency is rejected (no FX). Each asset's bars need canonical, strictly increasing, aligned dates; valid positive OHLC; and no gap above `max_gap_days`. Missing/malformed prices and unknown symbols/actions fail closed.

## Event and execution order

For each supplied session, in order:

1. Apply each split effective that session before its open: multiply held shares by the stated positive ratio. No price is adjusted by the simulator.
2. For a dividend ex-date, record a receivable from shares carried through the previous close. A signal from that previous close has not traded yet and therefore cannot gain that ex-date entitlement.
3. Pay due receivables into cash at the first supplied session on or after pay-date. Until then, a receivable remains part of marked equity, not available buying cash.
4. Execute only the prior session's close-time signal at today's open. A target switch sells the existing single long position first, then invests available cash into the target; `None` means cash. No same-close execution is possible. The first bar starts in cash.
5. Mark shares at the supplied close and include cash and receivables in equity.

One position at a time, long-only; fractional shares are retained through splits and trades, with no rounding or cash-in-lieu. Dividends are gross cash in GBP per share, with no withholding/tax. `pay_date` must be strictly after `ex_date`; payable dates may be beyond the supplied simulation horizon, in which case the unpaid amount remains an ending receivable. Split effective dates and dividend ex-dates must be on the supplied session timeline.

At most one action per symbol per effective/ex-date is allowed. Duplicate actions, and even a split plus dividend for the same symbol on the same date, are rejected rather than guessing ordering/share basis. Same-day actions on different symbols are accepted. Action lists are validated then deterministically sorted; replay does not depend on their input order. Cash, share quantities, prices, and modeled fees use binary floating-point with no rounding to whole shares or GBP pence; this is scenario accounting, not a settlement ledger. No cash interest, financing, or overnight holding charge is modeled (the supported portfolio is long-only and unlevered).

## Costs, turnover, and price caveat

The supplied open is only a **reference price**, not a claim that an order could execute there. For notional `q × open`, the model charges impact of `(spread_bps / 20,000 + slippage_bps / 10,000)` and separate commission of `commission_bps / 10,000`. The cost is debited on buys and deducted from sell proceeds; buys size fractional shares so modeled notional plus costs fits available cash. Result includes buy, sell and total gross turnover, impact cost, commission, trade records, and a daily equity curve. Ending equity marks an open position at the final close; it does not automatically liquidate it or charge a terminal sell cost. Rates are assumptions, not measured broker/market estimates; no liquidity, taxes, FX, market impact beyond those rates, or market-order guarantee is represented.

Bars must be raw/unadjusted for the supplied actions for economic interpretation. The code **cannot verify** that convention or validate a split price discontinuity; it does not adjust OHLC, back-adjust prices, or manufacture an executable post-action price. A caller must provide a coherent synthetic path with post-split prices on the new share basis. If prices already contain split/dividend adjustments, supplying actions can double-count effects. The action list must also be complete; omission of a corporate action cannot be detected from OHLC alone.

Signals are caller-supplied close-date targets and the engine consumes each only on the next session. It cannot prove that a signal itself was generated without future information, so callers must independently ensure that. Later signals cannot change earlier fills/equity by the replay ordering. One signal on the last bar is rejected because there is no next open.

## Limits

- This is a small transparent accounting simulator, not a strategy selector or a patched costed-holdout model.
- Supports only splits and gross cash dividends; no rights issues, spin-offs, mergers, special distributions, withholding, taxes, fractional-share cash-in-lieu, reinvestment election, short positions, or multiple simultaneous holdings.
- Same-symbol same-day mixed actions fail closed; one long position only; no leverage or borrowing.
- Tests use generated synthetic OHLC and actions only. Outputs do not establish expected returns, strategy profitability, an edge, execution feasibility, account protection, or trading readiness.
