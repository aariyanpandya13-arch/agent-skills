# Read-only demo snapshot coordinator

`reader/demo_snapshot.py` is a future-facing, injected-transport coordinator. It makes no network, broker, credential, filesystem, or trading calls itself and is not connected to `bot.py` or any exchange. It accepts the read-only `DemoHTTPSReader` public methods (`get_account_summary()`, `get_positions()`, `get_open_orders()`) and legacy local fake aliases (`get_summary()`, `get_orders()`); tests use in-memory synthetic fakes only.

## Operation

`DemoSnapshotCollector(transport, expected_account_id=..., clock=...).collect()` reads the three current-state endpoints, then rereads each after its conservative per-endpoint interval: account summary 5 seconds, positions 1 second, active orders 5 seconds. It never sleeps or retries. Early calls return `Progress(status="WAITING", wait_until=...)` without calling an endpoint too soon; call `collect()` again after that time. Transport adapters must independently respect the same limits (and any returned broker rate-limit headers), and raise/fail closed on throttling. If a transport call fails, the collector raises a stable, sanitized `SnapshotError` code without exposing exception text. No logs are written.

The current response shapes are based on the account, positions and active-orders field tables in `docs/BROKER_DATA.md`, which cite Trading 212's official endpoint references. This code accepts bounded JSON numbers: exact `int`/`Decimal` values and finite `float` values decoded by the current `DemoHTTPSReader` (converted through their shortest round-trippable decimal spelling; this cannot restore precision already lost by float decoding). Booleans and non-finite or out-of-range numbers are rejected. It also requires exact summary/position mappings, GBP account/wallet currency, bounded payload sizes, unique order IDs, ISO-8601 offset timestamps, and a strict active-order field/status subset. Unknown, absent, malformed, oversized or inconsistent data fails closed. Keep the subset narrow until verified against documented examples and demo fixtures; it is not a comprehensive broker SDK.

## Interpretation and limits

A returned snapshot always has `status="UNVERIFIED"`; both passes are non-atomic. `changed_during_capture` only says whether the supplied second response differed from the first; `False` does **not** prove consistency. Capture timestamps are observations made locally, not broker timestamps. The expected account ID is a caller assertion, not demo identity proof. `schema_verified`, `freshness_verified`, `demo_identity_verified`, `history_complete`, and `orders_authorized` remain false. The module has no historical fills, no history pagination, no manual-versus-bot attribution, and no order placement, cancellation, or trading authority. It must not be used as trade permission or as proof of a complete/reliable account state.

Run synthetic-only checks from the repository root:

```sh
python -m unittest discover -s tests -p 'test_demo_snapshot.py'
```
