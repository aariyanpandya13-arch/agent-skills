# Synthetic Trading 212 data mapper (offline only)

This tiny prototype maps only response-shaped **synthetic fixtures** for the official account-summary and open-positions schemas. It is pure Python: no transport, network, credentials, broker calls, decision logic, shadow integration, or order functionality. It does not alter the draft or authorize anything.

## Evidence and limits

Reviewed the public official API pages on 2026-12-24 UTC:

- [Account summary](https://docs.trading212.com/api/accounts/getaccountsummary.md): documented top-level `id` (integer), `currency` (ISO 4217 string), `cash` object (`availableToTrade`, `inPies`, `reservedForOrders` numbers), `investments` object (`currentValue`, `realizedProfitLoss`, `totalCost`, `unrealizedProfitLoss` numbers), and `totalValue` number.
- [Open positions](https://docs.trading212.com/api/positions/getpositions.md): documented `averagePricePaid`, `createdAt`, `currentPrice`, `instrument` (`currency`, `isin`, `name`, `ticker`), `quantity`, `quantityAvailableForTrading`, `quantityInPies`, and `walletImpact` (`currency`, `currentValue`, nullable `fxImpact`, `totalCost`, `unrealizedProfitLoss`). `AAPL_US_EQ` is the docs' ticker example.
- [API overview](https://docs.trading212.com/api): documents distinct Demo and Live hosts; says account/position/result values use primary account currency and multi-currency accounts are not supported through this API. A summary's ID does not prove which credential environment produced it.

This does **not** verify any runtime response, actual account, completeness, freshness, source authenticity, or demo provenance. `createdAt` must parse as an ISO 8601 date-time; no chronology is asserted. `totalValue` is copied, never derived or interpreted as cash-inclusive equity. Position instrument prices retain instrument currency; wallet values retain wallet currency. No FX conversion or valuation is computed. Null `fxImpact` remains null, not zero. Missing data is rejected, not defaulted.

## Fail-closed rules

Callers must explicitly pass `MappingContext(environment="demo", asserted_account_id=<positive exact int>, account_identity_asserted=True)`. The account-summary ID must exactly match. This is a caller assertion only, not identity verification; the positions endpoint itself carries no account ID. The account result, position-snapshot wrapper (including for an empty list), and each position always have `verified=False` and `authorized=False`. `map_open_positions` returns a `PositionSnapshot` containing its tuple of mapped positions.

The mapper accepts only exact known keys and documented nested shape. Numeric values accept exact Python `int` (not bool) or finite `Decimal`; float, strings, NaN, and infinity are rejected to avoid rounding or type ambiguity. Amounts are conservatively bounded to absolute value at most 10^18; Decimal coefficients are limited to 38 digits and exponents to -18..18. Account IDs must fit a positive signed 64-bit integer. These limits can reject legitimate extreme values rather than guess. When decoding JSON, use `json.loads(text, parse_float=Decimal)` before calling these functions. Decimal values keep exact numeric value, but this is not a raw-wire/audit capture.

Currencies are deliberately restricted to GBP/EUR/USD (a tiny known-code subset, not an exhaustive ISO registry); any other code, null, or missing field fails. Wallet currency must match the caller-provided account currency. Ticker validation accepts only the example-shaped uppercase `SEGMENT_SEGMENT_SEGMENT` subset; docs give an example, not a complete ticker grammar. ISIN syntax is checked conservatively. Duplicate ticker or ISIN rows (including ticker aliases for the same ISIN) fail rather than being aggregated. Quantity and prices must be positive; documented profit/loss and FX impact fields may be negative, other mapped amounts may not. Zero availability / pie quantity is allowed; zero total position quantity or a component quantity greater than total quantity is rejected. These conservative constraints may reject legitimate inputs rather than guess.

## Use and tests

From this directory: `python -m unittest discover -s tests -v`. Fixtures in `broker_mapping/fixtures.py` are invented examples only. The module is not wired into the bot, reader, risk engine, shadow mode, or any trade path.
