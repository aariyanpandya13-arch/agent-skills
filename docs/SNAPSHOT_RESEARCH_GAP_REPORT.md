# Snapshot-to-research/risk integration gap report

## Scope

`integration/snapshot_gap_report.py` is a strictly offline, read-only checklist over an explicitly supplied `reader.demo_snapshot.Snapshot`. It performs no transport calls and reads/writes no files. It emits no credentials, account identifiers, position details, prices, or order details. The module cannot create a `NormalizedAccountSnapshot`, risk approval, trade plan, authorization, or order. Its downstream readiness fields are permanently `False`.

The intended input is the current snapshot record produced by the injected `DemoSnapshotCollector` (which itself is exercised using an in-memory mock). A mock test only demonstrates that the software handles the supplied fixture as expected; it does **not** prove real broker access, DEMO identity, payload authenticity, completeness, or a coherent broker state. The report preserves `UNVERIFIED` and treats any caller-set verification/authorization marker as suspicious.

## Limited checks

The report checks the snapshot record shape, whether all six capture observation timestamps are ordered UTC values within the reader's 12-second span/15-second age bounds (relative only to caller-supplied `now_utc`), whether repeated reads were marked changed, and whether the mapped GBP summary/position values and open-order collection are present. These checks are descriptive structural/freshness sanity only; they do not independently verify the source or valuation.

## Why there is no feed-through

The existing hypothetical risk assessment requires normalized equity, daily opening equity, peak equity, daily realized P&L, consecutive losses, UTC trading day, a durable drawdown latch/reset state, confirmed account/holdings/FX scopes, complete positions and orders, and a separate fresh quote aligned with the state capture. The current read-only snapshot has no day-open or peak equity, loss streak, durable halt, complete/attributed fills or history, independent quote, or verified same-account/DEMO identity. It cannot establish all risk inputs. It also cannot establish a validated trading signal.

The offline research pipeline separately consumes local historical price series/benchmark and research configuration; the broker snapshot does not carry those. The hypothetical assessment additionally requires frozen reviewed parameters and a separately sourced fresh quote. These inputs must remain separate and independently validated; this bridge will not fabricate or infer them.

## Running

From the project root:

```sh
python -m unittest tests/test_snapshot_gap_report.py
```

Tests use static in-memory fixtures only. They assert that no network is involved, that the mock snapshot remains unverified, that changed/future snapshots and forged trust flags do not pass, that invalid inputs do not echo payload data, and that all downstream readiness flags remain false.
