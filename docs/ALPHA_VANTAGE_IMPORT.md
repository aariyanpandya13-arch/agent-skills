# Offline Alpha Vantage daily-data converter

`research.alpha_vantage_import.convert_alpha_vantage_daily` converts caller-provided
Alpha Vantage `TIME_SERIES_DAILY` JSON bytes into chronological OHLC bars for the
offline research data contract. It performs no file I/O or network access and has
no API key, credential, broker, order, or trading functionality.

```python
from research.alpha_vantage_import import convert_alpha_vantage_daily

bars = convert_alpha_vantage_daily(
    raw_json_bytes,
    expected_symbol="TSCO.LON",
    quoted_price_unit="GBX",  # caller must establish this explicitly
)
```

Both `expected_symbol` and `quoted_price_unit` are mandatory. The converter requires
the response metadata's `2. Symbol` to exactly match the caller's symbol, and accepts
only the explicit unit `GBP` or `GBX`. It sorts valid dated rows oldest-first, checks
positive finite OHLC values and OHLC consistency, and emits dictionaries with
`date`, `open`, `high`, `low`, and `close` fields. Prices use the research contract's
float representation. For `GBX`, the converter shifts the decimal scale by two places
using exact `Decimal` representation before converting to float; unsupported,
underflowed, or non-finite float results are rejected. It accepts the standard
`1. open` through `4. close` fields and optional `5. volume` (validated but omitted
from output). Dates must be canonical ISO dates, not in the future, and no more than
seven calendar days apart, in keeping with the research contract's default gap limit.

Input is limited to 1 MiB, 20,000 bars, 80 characters per numeric field, and 32 JSON
nesting levels. Duplicate object keys, provider `Error Message` / `Note` /
`Information` responses, missing or mismatched symbol metadata, malformed structures,
invalid prices, invalid OHLC relationships, and stale gaps fail closed with
`ResearchError`. Price values are expected as decimal strings, as in Alpha Vantage's
daily response; booleans and JSON numeric values are not accepted as prices.

## Offline tests

Run the repository test suite, including this converter's adversarial cases, with
`python -m unittest discover -s tests -v` from the repository root. The explicit
`tests` start directory is needed because this repository's `tests/` directory is not
a Python package; bare `python -m unittest discover` does not recurse into it.

## Ordinary limitations and caller responsibilities

- This is a parser and converter, not a source-authentication mechanism. Caller-supplied
  bytes and the provider-looking JSON structure do not prove that Alpha Vantage
  supplied the data. The matching response symbol is likewise not verified provenance.
- Alpha Vantage daily responses do not establish the quoted price unit in this tool.
  The caller must independently verify the correct unit for the chosen listing and
  explicitly pass it. A wrong caller-supplied `GBP`/`GBX` choice will be faithfully
  applied; the converter cannot detect it.
- GBX-to-GBP is only arithmetic scaling by 100. It is not FX conversion and makes no
  claim about exchange currency, broker display units, fees, taxes, or executable prices.
- The converter does not establish or transform corporate-action treatment. Any split,
  dividend, adjustment, survivorship, or other source-history behavior remains as
  supplied and must be reviewed by the caller; raw/unadjusted history is not guaranteed.
- The output is historical research input, not a quote, recommendation, forecast,
  order, or instruction to trade. Gaps over seven calendar days are rejected; holidays,
  suspensions, and source omissions may therefore require separate review rather than
  being silently bridged.
- The converter does not call a service, obtain an API key, or handle credentials.
  For real provider data, users must separately follow the provider's access terms and
  limits before supplying bytes themselves.
