# Offline order-lifecycle safety model

**Status: synthetic test utility only. It does not authorize trading, verify a broker, or connect to Trading 212.** The existing demo project remains unapproved for autonomous order writes; this addition does not isolate or disable the separate order-capable plugin/runtime.

## What this adds

`lifecycle/` is a pure, standard-library-only evaluator for a finite tuple of caller-authored abstract events concerning **one** entry order. It tracks requested quantity, reported fill deltas, remaining quantity where knowable, a separate reported protective-coverage quantity, validation issues, and a sticky halt. It does not call or import a broker adapter. It has no network, credential, filesystem, submit, cancel, amend, or account-mutation interface. The tests statically check the evaluator's import boundary and exercise synthetic event cases.

Every result is labelled `SYNTHETIC/UNVERIFIED`, has `broker_verified=False`, and has `trade_permission=False`—including a zero-fill rejection and a fully filled order with an equal reported protection quantity. No input or state produces approval. `prior_halt=True` stays latched; this package contains no reset operation.

## Relationship to existing checks

This does not duplicate the current `reconcile/` snapshot checks: those validate caller-supplied order quantity/status consistency, but do not model an event-by-event entry timeout or link fills to a separate protection-coverage observation. The existing `protection/` simulator models synthetic entry fills and stop-request/acceptance/rejection/timeout/stop-fill events; it does not model the lifecycle of an entry order opened for a requested quantity and then itself rejected or timed out. This new package addresses only that entry-order transition gap with an explicitly unverified coverage observation. It does not replace either existing model or establish broker behavior.

## Synthetic event vocabulary

Events are ordered by the tuple and must use contiguous synthetic sequence numbers starting at 1, one non-empty synthetic `order_id`, and finite positive `Decimal` quantities where required:

| Kind | Quantity | Abstract meaning |
| --- | --- | --- |
| `ORDER_OPENED` | positive requested quantity | Begin one synthetic entry lifecycle. |
| `ENTRY_FILL` | positive fill delta | Add a reported synthetic execution delta; overfill is rejected. |
| `ENTRY_REJECTED` | `None` | Terminal rejection only when no fill has been reported. |
| `ENTRY_TIMEOUT` | `None` | Outcome is unknown, not a rejection or proof of no fill. Latches halt. |
| `PROTECTION_COVERAGE` | nonnegative absolute reported quantity | Separate coverage observation; never an entry execution. |

An event order, schema, quantity and state are caller assertions, not broker DTOs or confirmed Trading 212 semantics. The model does not infer that an entry and protection are atomic, attached, OCO, broker-held, active, correctly sided, triggerable, or executable. A reported quantity match is arithmetic only.

## Fail-closed behavior

- Missing/repeated opens, unknown events, invalid IDs/quantities, sequence gaps, mixed order IDs, overfills, fills after terminal/timeout states, rejection after a partial fill, and contradictory/excess protection reports are refused and latch the halt.
- A reported fill that arrives without already reported equal-or-greater coverage latches `uncovered_fill`. Later coverage can change the displayed arithmetic to `REPORTED_MATCH`, but **cannot** clear that earlier halt. A reported shortfall also latches.
- An open/partially filled order at the end is unresolved and latches `entry_still_open`.
- Timeout leaves `entry_state=TIMED_OUT_UNKNOWN`; remaining quantity and coverage gap are unknown. Any known fill amount is only a reported lower bound. A later synthetic fill cannot resolve the timeout and is refused; a later coverage report also cannot resolve it.
- A rejection after a known partial fill is treated as ambiguous instead of guessing whether the remainder was rejected, cancelled, or otherwise handled. The model intentionally does not assign broker meaning to those transitions.
- For unknown outcomes, do not interpret a calculated gap or quantity as a real exposure estimate. This is a validator for test fixtures, not a live monitor or recovery procedure.

## How to use / limitations

Run offline unit tests with `python -m unittest discover -s tests -p 'test_lifecycle_model.py'` from the project root. The tests use synthetic `Decimal` values only and perform no network calls. Do not wire this module into a broker, an order-capable plugin, automated retries, or account control. It cannot independently establish input provenance, completeness, event ordering in the real world, current positions, broker acceptance, fill/cancel races, effective protection, or loss limits. It is not evidence that Trading 212 supports any specific attached-stop, partial-fill, cancellation, rejection, timeout, or OCO behavior; those semantics remain unknown unless established for the exact product and route by authoritative evidence.

No credentials were used, no network was accessed, no account was read or changed, and no orders were created, cancelled, or amended while implementing or testing this model.
