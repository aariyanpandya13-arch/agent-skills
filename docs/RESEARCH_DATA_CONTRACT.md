# Offline research data contract (schema version 1)

`research.data_contract.load_research_data(manifest_path)` reads **only local**
JSON and CSV files. It does not fetch, validate, or refresh market data and has
no broker or account-data interface. The returned `LoadedResearchData` can be
passed to the existing simulator as:

```python
from research.data_contract import load_research_data
from research.prototype import run_research

data = load_research_data("./my-data/manifest.json")
result = run_research(data.series, data.benchmark)
```

## Files

Keep the manifest and data CSV files in one directory (CSV files may be in
subdirectories of it). Use UTF-8 JSON and CSV. Paths in the manifest must be
relative `.csv` paths that resolve inside that directory; absolute paths,
`..` traversal, missing files, duplicate underlying files, and non-regular
files are rejected. `./` path spelling is permitted, but does not bypass
same-file detection: symlink paths, symlinked directories (including in the
manifest path), and hard links that alias another declared series are rejected. The exact CSV header is `date,open,high,low,close`; each row has a
canonical `YYYY-MM-DD` date and finite positive decimal OHLC values. No volume,
extra columns, blank fields, or boolean-like values are accepted.

Example manifest (create corresponding `prices/asset.csv` and
`prices/index.csv` files):

```json
{
  "schema_version": 1,
  "currency": "GBP",
  "provenance": {
    "provider": "Example data provider",
    "dataset": "Daily bars export",
    "retrieved_at": "2026-01-15",
    "notes": "Export supplied by the caller; not independently checked."
  },
  "universe": {
    "description": "Caller-selected UK shares",
    "membership_basis": "Caller assertion: members known as of the stated date",
    "as_of": "2026-01-15"
  },
  "price_convention": "unadjusted",
  "corporate_action_convention": "none",
  "benchmark": {
    "symbol": "UKX",
    "name": "Example benchmark",
    "currency": "GBP",
    "price_convention": "unadjusted",
    "corporate_action_convention": "none",
    "file": "prices/index.csv"
  },
  "assets": [
    {
      "symbol": "EXAMPLE",
      "name": "Example company",
      "currency": "GBP",
      "price_convention": "unadjusted",
      "corporate_action_convention": "none",
      "file": "prices/asset.csv"
    }
  ]
}
```

Every instrument must explicitly declare a symbol, name, currency, price and
action convention, and data file. The benchmark is separately identified and
must not share a symbol/file with an asset. Supported convention pairs are:

- `unadjusted` + `none`
- `split_adjusted` + `splits_only`
- `total_return_adjusted` + `splits_and_distributions`

The top-level convention declares the common interpretation: all assets and the
benchmark must match it. Currency must be `GBP` throughout. Any non-GBP series
is rejected; no FX rates, conversion, or implicit currency assumption are
provided. The caller is responsible for ensuring that the values actually
follow the declared conventions and are suitable/comparable for the research.

## Validation and resource limits

The loader rejects malformed or duplicate JSON keys, unsupported fields,
invalid dates/numbers, nonpositive prices, inconsistent OHLC, duplicate or
unordered dates, date sets that do not exactly align across assets and
benchmark, and gaps greater than `max_gap_days` (default: 7 calendar days, the
same cap used by the research simulator). Its bounded inputs are: 128 KiB per
manifest, 20 MiB per CSV, at most 100 assets, 20,000 bars per instrument, and
500,000 total bars, and at most 64 nested JSON containers. These are ingestion
safeguards, not data-quality certification. Inputs are opened via held directory
file descriptors and no-follow component opens; the loader does not rely on a
separate path check followed by a later open, so a symlink swap at that boundary
fails closed. The manifest's containing directory is the CSV root. This secure
mode requires POSIX `openat`-style `dir_fd` support plus `O_NOFOLLOW` and
`O_DIRECTORY`; on platforms without all of these, loading is refused with a
`ResearchError` rather than falling back to weaker path-based checks. The OS
must support regular local files and meaningful file identity (`st_dev`,
`st_ino`) for same-file/hard-link rejection.

The loader accepts daily observations and delegates core OHLC/order/alignment
validation to the same validator used by `run_research`. It does not know the
exchange calendar, so gaps of seven or fewer calendar days are not proof that
all expected trading sessions are present. The input must contain at least two
bars per instrument; the simulator may require substantially more for its
chosen training/holdout split and candidate lookback.

## What this does not establish

`provenance` and `universe` are **caller assertions** retained in
`LoadedResearchData.assertions`. They are not checked against a provider,
source URL, corporate-action records, historical index constituents, or other
evidence. In particular, a stated universe or membership date does **not**
prove point-in-time membership or remove survivorship bias. The loader does
not promise look-ahead/leakage prevention; chronological train/holdout logic
belongs to the research simulator and is not a guarantee against leakage in
the source data or caller's strategy choices.

No survivorship, point-in-time constituent, adjustment, or source verification
is performed. This loader does not model actual FX conversion, fees, spread,
taxes, liquidity, realistic execution, or corporate-action cashflows. Existing
simulator assumptions and caveats still apply. A valid load only means these
files satisfy this structural contract; it is not evidence of an edge or
investment recommendation.
