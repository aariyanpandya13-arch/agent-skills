# Offline demo portfolio planning input

`demo_planning.py` is a generic, offline-only validator for three user-provided planning values: an initial target total equity estimate, available cash, and known investment value (or `None` when unknown). Inputs use `Decimal`, integer, or decimal-string amounts; floats and booleans are rejected. Values must be finite, nonnegative, and within 18 significant digits, 14 integer digits, and 4 fractional places.

The input values are explicitly **user-provided and unverified**, not a broker snapshot or verified account state. The target is an initial estimate, not a maximum live-market equity amount or a risk limit; actual values may change. If known cash plus known investments exceeds the target, validation rejects the input and asks for corrected values or clarified assumptions. The target is never added to the component amounts. Do not include cash again in the known investment value.

The summary classifications are informational only. When investment value is unknown, the combined component total and target difference remain unavailable. Even when cash and investment figures are provided, positions/instruments and open orders remain unknown because this validator does not inspect an account; unknown must not be treated as empty. A below-estimate difference is only an unexplained difference, not evidence of empty holdings or orders.

This module makes no broker calls, reads no credentials, selects no investments, creates no orders, and contains no trade approval or risk enforcement. It is not connected to `bot.py` or an operational workflow. It does not provide investment advice.

## Tests

Run the full offline unit suite from the repository root (no network or broker credentials required):

```bash
python -m unittest discover -s tests -v
```
