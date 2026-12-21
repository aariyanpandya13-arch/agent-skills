# Trading 212 target-quantity bot setup

This document covers only `bot.py`, the small AAPL quantity example in this repository. It uses the documented current endpoints: `GET /api/v0/equity/positions`, `GET /api/v0/equity/orders`, and—only when submission is enabled—`POST /api/v0/equity/orders/market`.

## Safe defaults

- `T212_ENV` defaults to `demo`; `T212_DRY_RUN` defaults to `true`.
- Dry-run mode reads positions and active orders, prints the proposed quantity, and never sends a POST.
- GitHub Actions runs only on manual `workflow_dispatch`, uses DEMO credentials, explicitly sets demo + dry-run, and serializes bot workflow runs. There is no scheduled trigger.
- Never put credentials in source, logs, chat, or committed files. Configure repository Actions secrets `T212_DEMO_API_KEY` and `T212_DEMO_API_SECRET` only if you intend to run the demo workflow.

## API key scopes

Create environment-specific API credentials in Trading 212. For a read-only dry run the key needs the **portfolio** scope (to read positions) and **orders:read** (to inspect active orders). A key used to submit a market order also needs **orders:execute**. Grant only scopes needed, and use DEMO credentials for this demo workflow. The bot authenticates with HTTP Basic Auth using the API key and secret. Refer to Trading 212's current docs for account eligibility and scope names:

- [Open positions](https://docs.trading212.com/api/positions/getpositions.md)
- [Pending orders](https://docs.trading212.com/api/orders/orders.md)
- [Place a market order](https://docs.trading212.com/api/orders/placemarketorder)

## Local dry-run

Install Python 3.11+ and `requests`, then set credentials in your shell without saving them in the repository:

```bash
python -m pip install requests
export T212_API_KEY='your-demo-key'
export T212_API_SECRET='your-demo-secret'
# These are the defaults; setting them explicitly is clearer.
export T212_ENV=demo
export T212_DRY_RUN=true
python bot.py
```

Run the network-free mocked unit tests with:

```bash
python -m unittest discover -s tests -v
```

The tests use fake sessions/responses and do not contact Trading 212 or place trades.

## Explicit order submission (risk warning)

Do not use real credentials casually. Local order submission is disabled by default. A demo order can be enabled with `T212_ENV=demo` and `T212_DRY_RUN=false`; that still submits to the paper-trading account. **Live order submission is not used by the workflow and must never be enabled there.** To submit live locally requires all three settings: `T212_ENV=live`, `T212_DRY_RUN=false`, and `T212_ENABLE_LIVE_TRADING=I_UNDERSTAND_REAL_ORDERS`, plus live credentials with the scopes above. This is a deliberate, conspicuous opt-in, not a guarantee of safety. Test only with mock sessions in development; never use actual live credentials to validate code or tests.

The bot checks the account snapshot and current active-order list immediately before considering a buy and skips when any active BUY or SELL order for the ticker is present. This is **not an atomic lock**: an external/manual order or another client can be submitted after the check, before this bot's submission. Workflow concurrency prevents simultaneous runs of this GitHub workflow only; it does not coordinate with other clients, local runs, or manual Trading 212 activity.

Trading 212's market-order endpoint is **not idempotent**. A network timeout, connection loss, or ambiguous/failed response may happen after the broker has accepted an order. Never automatically retry an uncertain submission. Manually reconcile order history and the account in Trading 212 before deciding what to do. This program cannot guarantee that duplicates will never occur, nor that a submitted order has filled at any particular price. The user remains responsible for checking orders and positions.

## Failure behavior

The bot requires successful HTTP status checks, bounded request timeouts, JSON-list responses, the documented nested `instrument.ticker` and numeric `quantity` position schema, and recognizable order ticker/status/side fields. Missing, malformed, unknown, timed-out, or failed API data stops the run before any order submission. Quantities are rounded down to four decimal places; an amount below that precision is skipped.
