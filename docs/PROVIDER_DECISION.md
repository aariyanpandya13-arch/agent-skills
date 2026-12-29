# Alpha Vantage research decision adapter

`research.provider_decision.assess_provider_research` accepts **caller-supplied** Alpha Vantage `TIME_SERIES_DAILY` JSON bytes for one or more assets plus a benchmark, converts GBP/GBX prices offline, aligns all completed daily calendars, then calls the existing `assess_hypothetical` path. That path retains its existing history validation, frozen-parameter checks, independent fresh quote checks, account checks, and both offline guards.

## Trust and scope

- No HTTP, broker, account access, persistence, order creation, or quantity/notional output is implemented.
- Every provider response, symbol identity, price unit, quote origin, and account field remains **unverified caller input**. An explicit `unit_mapping_confirmed=True` is an attestation only; it does not verify the data. `ProviderDecisionReport` permanently reports `provider_provenance_verified=False`, `account_provenance_verified=False`, `research_only=True`, and `actionable=False`.
- Supply an explicit `price_unit_by_symbol` mapping covering each asset symbol **and** the distinct benchmark symbol exactly once, using only `GBP` or `GBX`. `unit_mapping_confirmed` must be the caller's literal `True`. The importer checks response symbol metadata against each requested symbol, but that is not proof of provenance.
- Supply the existing `FrozenParameters`, the ordinary existing `NormalizedAccountSnapshot` unchanged, and a separate existing `Quote`. The adapter never flips, fills, or infers account flags. Existing assessment rejects false/unconfirmed account conditions. The quote is required to be a `Quote`, must pass the existing freshness/symbol checks, and is rejected if its price rounds to the same float as any supplied asset historical close. Because the research history contract uses floats, this deliberately errs on the side of rejecting a possibly reused close; it cannot prove where a caller obtained a quote.
- Asset and benchmark histories must have exactly the same ordered date list. Existing assessment validation also requires canonical OHLC bars and completed, non-stale history. Mismatches and malformed inputs raise `ResearchError` rather than being repaired.

## Example shape (no real data)

```python
report = assess_provider_research(
    {"AAA": caller_asset_json_bytes, "BBB": caller_other_asset_json_bytes},
    caller_benchmark_json_bytes,
    benchmark_symbol="INDEX",
    price_unit_by_symbol={"AAA": "GBP", "BBB": "GBX", "INDEX": "GBP"},
    unit_mapping_confirmed=True,
    parameters=frozen_parameters,
    account=normalized_account_snapshot,
    quote=separately_supplied_quote,
    now_utc=now_utc,
    trusted_utc=trusted_utc,
)
```

The example variables are caller-provided values, not verified data. An `ASSESSED_HYPOTHETICALLY` result describes research only; it is not trade approval, broker verification, or authorization. Keep raw samples synthetic unless the caller has independently obtained and reviewed permitted data.
