# Offline safety-review integration

`integration.offline_safety_review.review_offline_safety` joins three existing
local-only components for review:

1. `reader.demo_snapshot.DemoSnapshotCollector` output (commonly produced with
a synthetic, read-only transport), summarized by `build_gap_report`;
2. the separately supplied endpoint evidence bundle, checked by
`broker.snapshot_evidence.evaluate_snapshot`; and
3. caller-supplied evidence envelopes, checked by
`safety.preflight_evidence.assess_preflight`.

The collector result and endpoint evidence remain separate. Similar payloads or
close timestamps do not establish that the endpoints were authenticated, came
from the same real account, or were acquired atomically. The preflight gate
checks envelope shape, binding labels and time bounds, not truth or provenance.
The integration emits only compact statuses and issue codes; it does not copy
account values, positions, order rows, or raw evidence into its report.

## Behavior

- Top-level `status` is always `REVIEW_ONLY`.
- `actual_state_verified`, `evidence_claims_verified`, `trading_enabled`, and
  `orders_allowed` are always false.
- Missing, malformed, inconsistent, or exceptional component inputs produce a
  blocked component and stable issue code; exception text and raw payloads are
  not included.
- Even a locally `CONSISTENT_UNVERIFIED` endpoint result remains an unverified
  caller-data check. It is not authorization, operational readiness, or a
  production-safety claim.
- `now_utc` and all evidence are caller-supplied. The integration does not
  authenticate timestamps, identities, approval claims, data lineage, runtime
  isolation, protection state, or account scope.

## Synthetic test

Run from the project root:

```sh
python -m unittest discover -s tests -v
```

`tests/test_offline_safety_review.py` exercises the collector with fabricated
fixture payloads and a deterministic clock. It uses no account, credentials,
network, broker, order, or execution path. Tests assert fail-closed behavior;
they do not establish that the bot is production-safe or ready to trade.
