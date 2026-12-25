# Explicit Trading 212 demo HTTPS reader

`reader/demo_https.py` adds a small, opt-in transport. Importing the module or
constructing `DemoHTTPSReader(api_key, api_secret)` performs **no network I/O**.
Only explicitly calling `get_account_summary()`, `get_positions()`, or
`get_open_orders()` makes a request.

```python
from reader.demo_https import DemoHTTPSReader

reader = DemoHTTPSReader(api_key, api_secret)  # caller supplies credentials
summary = reader.get_account_summary()         # explicit network read
```

Credentials use Trading 212 API key/secret HTTP Basic authentication. Supply
them directly from the caller's secure handling; this module has no credential
store or prompt. Do not put credentials in source control, command history, or
logs. Key and secret must be non-empty, bounded visible ASCII; CR/LF and other
control/whitespace are rejected (a colon is rejected in the key). The reader's
repr and raised errors do not include credentials or underlying exception text.
It does not log. The returned JSON is returned to the caller as a dict or list.
Integer JSON tokens remain exact Python integers; fractional and exponent-form
numbers are parsed as exact `Decimal` values (never binary floats). Numeric
tokens are bounded to 128 characters, 38 coefficient digits, and an exponent
from -308 through +308. These bounds complement the 1 MiB response cap.

## Fixed transport contract

- Host is the literal `demo.trading212.com`; TLS uses Python's default
  certificate validation and hostname checking. No caller-set host, URL,
  query, proxy, redirect behavior, or HTTP method is supported.
- The only requests are `GET` to these documented demo API paths:
  - `/api/v0/equity/account/summary` — top-level JSON object; minimum interval 5s.
  - `/api/v0/equity/positions` — top-level JSON list; minimum interval 1s.
  - `/api/v0/equity/orders` (pending/open orders) — top-level JSON list; minimum
    interval 5s.
- Default timeout is 5 seconds; callers may only select 0.1–10 seconds.
  Response bodies are limited to 1 MiB. There are no retries. Monotonic
  per-endpoint start-rate limits are shared process-wide across all reader
  instances and all credentials: the same endpoint's interval is reserved
  before I/O, so network, status, content-type, and JSON failures count too.
  This deliberately conservative throttle can make independent accounts or
  callers in one process rate-limit each other. It retains only endpoint names
  and timestamps in memory, not account identifiers or credentials; it is not
  persistent and does not protect other processes or applications.
- Only HTTP 200 and one `application/json` Content-Type are accepted. Redirects
  (3xx), auth/permission errors, other statuses, malformed UTF-8/JSON,
  duplicate JSON object keys, NaN/Infinity, out-of-bounds numeric tokens,
  oversized bodies, and wrong
  top-level JSON types fail closed with a sanitized `DemoHTTPSReadError.code`.
  This is a transport and top-level-shape check, not validation of every field
  or proof of a complete/fresh broker snapshot.

## Safety boundaries and limitations

This code has no order, cancel, write, live-host, or arbitrary-request method.
That only describes this module's behavior: it does **not** prove the API key is
read-only or restricted to a demo account. Trading 212 keys may be order-capable;
never infer permission scope from the demo hostname or this client's GET-only
interface. The host name is not proof of the intended account's identity, and
this client does not verify which account the credentials identify. No runtime
or OS isolation is provided. A consumer may also retain or misuse returned data
or credentials. Keep this transport out of automated trading until independently
reviewed and explicitly authorized.

Tests in `tests/test_demo_https.py` replace stdlib `HTTPSConnection` with in-memory
mocks. They make no external network or account/API calls. No live request was
made while implementing this module.

API reference: <https://docs.trading212.com/> (Equity API endpoint and rate-limit
reference; check current official docs before relying on API behavior).
