# Offline snapshot evidence checks (not broker verification)

## Purpose and limits

`broker.snapshot_evidence.evaluate_snapshot` checks caller-supplied, response-shaped data for narrow structural issues, UTC freshness, and capture-time skew. It maps the account summary and open positions with the existing strict mapper, checks active-order IDs for validity/duplicates, and checks documented order/fill IDs in history rows. It does not join fills to orders, reconstruct balances, compare account valuation to position values, establish ownership, or decide whether any trade should occur.

The component is deliberately offline: it has no transport, credential, network, filesystem, broker, order, or execution capability. Inputs must be supplied by the caller. Unit fixtures are explicitly synthetic, not account values. Empty active-order/history lists are accepted only when the caller explicitly marks the endpoint capture complete; this is still an unverified assertion.

A no-issue report is labelled `CONSISTENT_UNVERIFIED`, not verified, and always has `broker_verified=False`, `authorized=False`, and `trade_permission=False`. A discrepancy yields `BLOCKED`. The report also lists fixed evidence gaps on every outcome. It is neither permission to connect a broker nor an acceptance gate.

## Inputs and fail-closed checks

Provide one `EndpointCapture` for each documented route: account summary, positions, active orders, and paginated order history. Each contains the exact expected route label, caller-supplied payload, UTC capture time, exact boolean `complete=True`, and a positive page count (one for non-history endpoints). History payload is the flattened list of `{order, fill}` items after caller-side pagination; a positive `pages_seen` and `complete=True` do not prove that the full broker history was fetched.

- Account summary and positions are mapped with `broker_mapping`: exact known fields, explicit caller-asserted DEMO/account context, bounded exact numeric types, and no defaulting missing values.
- Active order rows need a unique positive integer `id`. History rows need `order.id` and `fill.id` positive integers. Duplicate fill IDs are blocked as likely overlapping/ambiguous history rows; repeated history order IDs are allowed because multiple fill rows may refer to an order. This is only a minimal shape check, not order/fill reconciliation.
- Every route, completeness flag, timestamp, history-page count, and manual assertion is supplied by the caller and is not authenticated here. Captures must be UTC-aware, no later than evaluation, under the stated maximum age, and within the stated maximum capture skew.
- Five exact-`True` manual assertions are required: DEMO environment confirmed; account identity checked; same account used for all endpoints; capture times represent acquisition times; and manual activity reviewed. These assertions are recorded prerequisites for review, not verification.
- Any invalid mapping or input, incomplete capture, duplicate active-order ID, invalid ID, future/stale capture, excess skew, or absent assertion blocks the result. No missing number is replaced with zero.

## Known evidence gaps

Equal/nearby timestamps do not make separate API reads atomic. Account summary ID does not identify DEMO versus Live; the positions endpoint has no account ID. A caller-provided route label cannot prove which endpoint produced a payload. Current docs do not establish complete history retention, event ordering, fill/order cardinality, or reliable attribution of manual activity to a bot. The checks also do not test broker key permissions, protective stops, atomic entry-plus-stop behavior, runtime isolation, or actual account state. Manual Trading 212 activity remains outside this tool and must be reviewed independently.

Use the existing docs for source boundaries and schema provenance: [`BROKER_DATA.md`](BROKER_DATA.md), [`OFFICIAL_BROKER_EVIDENCE.md`](OFFICIAL_BROKER_EVIDENCE.md), and [`SOURCE_BOUNDARY_TESTS.md`](SOURCE_BOUNDARY_TESTS.md). Those records cite the reviewed official Trading 212 account-summary, positions, active-orders, and historical-orders pages. Documentation is not runtime validation.

## Offline tests

Run `python -m unittest discover -s tests -v`. `tests/test_snapshot_evidence.py` uses only the pre-existing response-shaped synthetic fixtures and checks failure behavior; it makes no network or broker calls.
