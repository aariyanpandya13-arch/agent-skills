# Offline hypothetical decision flow

`research/hypothetical_decision.py` composes a **caller-supplied local history**, an explicitly frozen parameter set, one normalized account snapshot, and a separate caller-supplied quote. It does not fetch data, persist decisions, connect to a broker, or submit/prepare orders.

## Selection and evaluation

- The caller supplies `FrozenParameters(parameter_set_id, lookback, stop_fraction)`. The function validates these settings but never searches parameter alternatives or selects parameters from the observed evaluation.
- Existing `research.validation._validate_inputs` checks OHLC values, ordering, aligned dates, and stale gaps. The latest daily bar must be completed (strictly before the UTC evaluation date) and no more than four calendar days old.
- Each symbol is ranked by close-to-close momentum over the fixed lookback. Only positive momentum is eligible; greatest return wins, with ascending symbol as a deterministic tie-break. No positive candidate means no selection.
- A separate `Quote(symbol, price_gbp, quoted_at)` must match the selected symbol and pass freshness/skew checks. The daily close is never used as entry/quote.
- The stop reference is derived from the quote and frozen stop fraction. The result contains no quantity, notional, order payload, or broker-ready object.

## Snapshot and guards

`NormalizedAccountSnapshot` is the sole account input. The same equity, UTC capture time, and position records are projected into both guards; `budget/guard.py` receives the literal scope identifier, while `risk/engine.py` accepts only the scope-confirmation flag. The flow cross-checks that identifier against the budget projection, the shared confirmation flags, and the equity/time/holding projections before combining outcomes. Unknown, malformed, incomplete, stale, future, inconsistent, or ambiguous state fails closed. Any holding blocks a new-position assessment, and active/unknown orders are blocked by the budget guard. Both guards must approve for status `ASSESSED_HYPOTHETICALLY`; one denial or exception blocks the combined result. Result flags always say `hypothetical_only=True`, `non_actionable=True`, `broker_verified=False`, and `order_authorized=False`.

## Important limitations and bypasses

- These guards consume caller assertions. A caller can fabricate `scope`, completeness, currency conversion, timestamps, prices, holdings, or order statuses; matching projections only proves internal consistency, not provenance or broker truth. A user can also bypass this module and call either existing guard or other project code directly.
- Caller-provided history/quotes may be wrong, delayed, adjusted inconsistently, or non-representative. The composition is not connected to a data feed and does not verify symbol identity, market status, liquidity, FX, fees, spread, tax, corporate actions, survivorship, or realistic execution. A stop reference is not a stop order or a guarantee; gaps/slippage can exceed the hypothetical risk amount.
- Prior learned/researched strategy results are **not automatically validated or guaranteed** by this flow. Positive historical momentum and passing arithmetic checks are not evidence of an edge, future returns, or safety.
- The output is research-only and must not be interpreted as permission to trade, investment advice, or evidence that a demo/live account has been checked.

The tests exercise normal composition plus stale data, mismatched symbols, inconsistent state, holdings, pending orders, clock/currency uncertainty, and exception fail-closed behavior. Run this suite with `python -m unittest discover -s tests -p 'test_hypothetical_decision.py'`; it uses standard-library `unittest` cases. No existing bot entry point or order-capable plugin is changed.
