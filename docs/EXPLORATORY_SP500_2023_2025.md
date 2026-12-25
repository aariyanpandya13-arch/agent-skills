# Exploratory SP500 close-only backtest (2023–2025)

**Status:** isolated, illustrative research only. This is not validated strategy evidence, not the demo bot's GBP simulator, and not a trading recommendation. No broker credentials, account data, orders, or raw market-data file were used or saved.

## Result manifest

- **Source:** FRED series `SP500` (S&P 500 daily close/index points), sourced from S&P Dow Jones Indices LLC and retrieved via the FRED graph CSV export.
- **Exact bounded source URL:** <https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500&cosd=2022-11-01&coed=2025-12-31>
- **Observed usable closes:** 794, 2022-11-01 through 2025-12-31. Blank calendar/holiday rows are discarded. First test return ends 2023-01-03; last is 2025-12-31. The return series starts from the prior close on 2022-12-30 so the first test interval is included.
- **Pre-specified rule:** long-only/flat 20-observation simple moving average. At each close, signal long only if that close is strictly above its inclusive trailing 20-close average; otherwise flat. A close signal is filled at the **next observed close**, and exposure starts only after that fill; therefore the interval ending at index `i` uses the signal from `i-2`. This extra-close delay avoids same-close look-ahead.
- **Friction assumption:** 10 basis points (0.10%) per unit of one-way turnover at each 0↔1 change. No leverage or shorting; flat/cash intervals earn 0%. Net interval return is `(1 + position × close_return) × (1 − 0.001 × turnover) − 1`. There were 69 charged transitions. This is a transparent hypothetical cost, not a quote for any broker or asset.
- **Benchmark:** uncosted buy-and-hold price-index change over the same close-to-close window. It is not a total-return benchmark.
- **Annualization:** CAGR is `(ending growth factor)^(365.25 / 1097) − 1`, using 1,097 calendar days from the 2022-12-30 baseline close through 2025-12-31. Maximum drawdown is the worst daily compounded-equity decline from a prior peak, with initial growth-of-1 = 1 included.

| Measure | 20-day SMA, 10 bp/side | Price-index buy & hold |
|---|---:|---:|
| Cumulative change | +26.2573% | +78.2914% |
| CAGR (calendar-day annualized) | +8.0721% | +21.2313% |
| Maximum drawdown | −15.0396% | −18.9022% |
| Ending growth of 1 | 1.262573 | 1.782914 |
| Close-to-close intervals | 752 | 752 |

The SMA was long for 547 of 752 intervals (72.74%). These are historical index arithmetic only; the one-period comparison is not evidence of a persistent edge. The model underperformed this benchmark on this chosen period, while its calculated drawdown was smaller.

## Reproduce / test

From the repository root, with outbound access to the public FRED CSV URL:

```sh
python research/exploratory_sp500_2023_2025.py
python tests/test_exploratory_sp500_2023_2025.py
```

The script makes no network request on import; it fetches only when invoked as a script, keeps the CSV in memory, prints summary metrics, and does not save or print the raw observations. The seven unit tests are offline and cover CSV parsing, SMA timing, next-close delay and cost arithmetic, import-time I/O, invalid costs, direct-input validation, and initial-equity drawdown accounting.

**Execution and provenance:** the bounded CSV's full extracted table was available from the public FRED page reader on 2026-12-25. I reconstructed all 794 nonblank observations from that cached table, passed them through this script's `parse_csv` and `calculate_metrics` functions, and independently reproduced the counts and every displayed metric above. The raw observations were not saved in the repository. The script's own direct Python HTTP request timed out, so its live-download path was not exercised end-to-end; the saved unit tests do not claim to verify live network availability.

## Important limitations and data-use note

- FRED identifies the series as daily close/index values and names S&P Dow Jones Indices LLC as the source. These are **index closes only**, not investable instrument fills or a total-return series. Dividends are absent.
- This is not in GBP, not a GBP portfolio result, and must not be fed into the existing GBP simulator. There is no FX conversion, real order timing, spread, slippage, market impact, liquidity, tax, financing/cash yield, or broker-specific charge model. The 10 bp setting is only an explicit toy friction assumption.
- A short, single historical sample with one deliberately fixed rule is not a validated market-data/holdout study. No tuning was performed after seeing these results; no claim of future performance is made.
- **Data rights:** FRED's terms say third-party series remain subject to their owners' restrictions and direct users to obtain permission before use beyond personal use. The SP500 series notes identify S&P Dow Jones Indices LLC as owner/source and expressly say reproduction of the S&P 500 in any form is prohibited without prior written permission. Do not treat FRED access, this calculation, or the derived metrics as a reuse/reproduction license; do not redistribute the observations or outputs in a way that reproduces the series. Check with S&P Dow Jones before any broader reuse. This note is not a legal determination. Sources: <https://fred.stlouisfed.org/series/SP500> and <https://fred.stlouisfed.org/docs/api/terms_of_use.html>.

## Files added

- `research/exploratory_sp500_2023_2025.py`
- `tests/test_exploratory_sp500_2023_2025.py`
- `docs/EXPLORATORY_SP500_2023_2025.md` (this manifest and caveats)
