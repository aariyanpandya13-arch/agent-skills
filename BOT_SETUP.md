# Trading 212 target-quantity bot setup

This document covers only `bot.py`, the small AAPL quantity example in this repository. The bot is deliberately **demo-only** and read-only: it can call `GET /api/v0/equity/positions` and `GET /api/v0/equity/orders`; it contains no broker order-submission request.

## Safety behavior

- `T212_ENV` defaults to `demo`; every other value, including `live`, is rejected before any API request. There is no live URL or live-trading opt-in in `bot.py`.
- `T212_DRY_RUN` defaults to `true`. Dry-run reads demo positions/orders and prints a proposed quantity; it never sends a POST.
- A non-dry-run invocation is blocked and records `blocked_before_submission` only if the read-only snapshot shows an unmet target and no active order. If the target is already met or an active order exists, execution returns earlier without writing an intent. **No broker POST is sent in any case.**
- For local use, the advisory halt/intent file defaults to `~/.local/state/trading212-bot/state.json`; `T212_STATE_DIR` can point elsewhere. Directory/file permissions are restricted and writes are atomic. Missing state means no halt; corrupt, malformed, symlinked, wrongly owned, or overly permissive state stops execution.
- This is not durable or shared safety state. GitHub-hosted runners are ephemeral: local state is discarded between workflow runs. It is advisory and can be bypassed by changing `T212_STATE_DIR` or deleting/replacing the file; missing state explicitly means no halt. There is no tamper-proofing, shared lock, or guarantee that a halt survives. Do not rely on it as an enforcement boundary.
- The bot never submits orders, so there is no automatic retry path. The ledger can represent `submitted` and `unknown` for safety-state validation, but the bot has no submission path to produce those states. No reset or recovery guarantee is made; reconcile directly in Trading 212 before any operator-managed state change.
- GitHub Actions runs only on manual `workflow_dispatch` and only executes mocked, network-disabled unit tests. It has no credentials, does not run `bot.py`, and makes no broker requests.
- Never put credentials in source, logs, chat, or committed files. Credentials are not needed for tests or the workflow.

## API key scopes

For a read-only dry run, use demo credentials with the **portfolio** scope (positions) and **orders:read** (active orders). Grant only scopes needed. The bot authenticates with HTTP Basic Auth. Refer to Trading 212's current docs:

- [Open positions](https://docs.trading212.com/api/positions/getpositions.md)
- [Pending orders](https://docs.trading212.com/api/orders/orders.md)

## Local dry-run

Install Python 3.11+ and `requests`, then set demo credentials in your shell without saving them in the repository. This optional manual run makes read-only demo API requests; the CI workflow deliberately does not run it:

```bash
python -m pip install requests
export T212_API_KEY='your-demo-key'
export T212_API_SECRET='your-demo-secret'
export T212_ENV=demo
export T212_DRY_RUN=true
python bot.py
```

Run the network-free mocked unit tests with:

```bash
python -m unittest discover -s tests -v
```

The tests use fake sessions/responses or a real `requests.Session` with an in-memory adapter, and globally deny socket connections. They do not contact Trading 212 or place trades.

## Failure behavior

The bot requires successful HTTP status checks, bounded request timeouts, JSON-list responses, the documented nested `instrument.ticker` and numeric `quantity` position schema, and recognizable order ticker/status/side fields. Missing, malformed, unknown, timed-out, or failed API data stops the run. Quantities are rounded down to four decimal places; an amount below that precision is skipped. No bot invocation submits an order; protective-stop guarantees are not implemented, so order execution remains deliberately blocked.
