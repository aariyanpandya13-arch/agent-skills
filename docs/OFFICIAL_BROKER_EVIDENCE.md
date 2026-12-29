# Trading 212 official API evidence — safe DEMO research

**Observed:** 2026-12-22 (UTC). Public documentation only; no broker API request was made. No credentials were requested, collected, or written; no orders were placed.
**Public-doc update reviewed:** 2026-12-29 (Europe/London). The original evidence below records the 2026-12-22 review; the additions dated 2026-12-29 reflect the cited pages as rechecked on that date. Neither review tests current API behavior or historical behavior against an account.

## What the official docs establish

- **Environment / scope:** API reference labels the Public API beta and says its base paths are `https://demo.trading212.com/api/v0` (Paper Trading/Demo) and `https://live.trading212.com/api/v0` (real money). It says supported accounts are Invest and Stocks ISA; order execution uses primary account currency and multi-currency accounts are not supported through the API. Demo host is documented, not independently tested.
- **Order interface:** distinct endpoints create one order each: `POST /equity/orders/market`, `/limit`, `/stop`, `/stop_limit`. Stop requires `ticker`, signed `quantity`, `stopPrice`, and `timeValidity`; stop triggers a market order. Stop-limit has `stopPrice` and `limitPrice`, then places a limit order on trigger. The four reviewed placement pages each describe a single-order request/response schema (order ID, status, createdAt, type, quantity, side, ticker, optional stop/limit prices); these pages do not document a parent/child, attached-stop, bracket, or atomic multi-leg request/response. **Atomic entry+attached stop is therefore not established by these reviewed docs**—this is not evidence that no such feature exists elsewhere in the documentation, product UI, or a later API version. A stop-market trigger is not a guaranteed fill price; docs describe market execution, and market orders explicitly carry slippage risk. All four placement POSTs (market, limit, stop, stop-limit) are explicitly labeled non-idempotent; the docs warn repeating a request may create duplicate orders, so an uncertain outcome must not trigger a blind retry.
- **History / fills:** `GET /equity/history/orders` is documented at 20 requests/minute. Query supports cursor, ticker filter, and limit (max 50); global pagination instructions say default limit 20, follow `nextPagePath` until null. Historical result schema pairs `fill` and `order`: fill has `id`, `filledAt`, `price`, `quantity`, `type`, `tradingMethod`, wallet impact; order has `id`, `createdAt`, `ticker`/instrument (including ISIN), side, requested `quantity`, `filledQuantity`, status and type. This is evidence that the reference exposes fill-level execution records and useful join keys, not proof of completeness or exact behavior under partial fills/corrections. The docs do **not** specify chronological sort order. The history endpoint page calls `cursor` an integer, while general pagination calls it string-or-number and directs clients to use the entire returned `nextPagePath`; follow the latter rather than inventing cursor arithmetic.
- **Identity / instrument metadata:** `GET /equity/account/summary` (1/5s) returns primary trading account `id`, primary currency, cash and investment metrics; docs say it is the account number visible in-app. It does not, by itself, identify the intended DEMO vs live credential environment. `GET /equity/metadata/instruments` returns accessible instruments with unique `ticker`, ISIN, name, currency, type, etc.; data refreshed every 10 minutes, rate limit 1/50s. Do not map by display name alone.
- **Authentication and limits:** official guide specifies API key + secret via HTTP Basic authentication; no authenticated calls were made. Help Centre says keys may differ between real and demo accounts and secret is shown once; create/use only a demo-specific key if later authorized, with least permissions (read-only while researching) and IP restriction. Per-account rate limiting; responses advertise rate-limit headers. General docs give max 50 pending orders per ticker/account. Relevant published limits: history GET 20/min; market POST 50/min; limit, stop, and stop-limit POSTs 1/2s each; pending-orders GET 1/5s; cancel-order DELETE 50/min; account summary 1/5s; instruments 1/50s. The cancel page says cancellation is not guaranteed if filling is already underway and a successful response means the cancellation request was accepted; it does not establish that the order is now cancelled.

## Public-doc update (reviewed 2026-12-29 Europe/London)

These additions are limited to what the linked official endpoint references state. A response schema or listed HTTP status is not evidence of live account behavior.

- **Timeouts:** stop-order placement and cancellation references list HTTP 408 as “Timed-out.” They do not say whether the requested action was processed before timeout or define a safe retry/reconciliation procedure. The stop placement reference separately warns the endpoint is non-idempotent and repeated requests may create duplicate orders; do not infer that retrying after a timeout is safe.
- **Stop trigger:** during regular trading hours, the stop reference says a buy stop triggers when the ask reaches or exceeds `stopPrice`, and a sell stop when the bid reaches or falls below it; triggering places a market order. This documents trigger conditions, not a guaranteed execution price or fill.
- **Cancellation:** the cancellation reference says a successful response means the cancellation request was accepted, and cancellation is not guaranteed if filling is already underway. Acceptance is not confirmation of a cancelled order; the existing reconciliation gate remains.
- **Account summary:** the response schema describes `cash.availableToTrade` as funds available for investing, `cash.reservedForOrders` as funds reserved for pending orders and unavailable for new trades, and `cash.inPies` as uninvested cash inside pies. It also lists primary currency, the primary trading account ID (same ID shown in the app), investment metrics and `totalValue`. The reference does not promise freshness, cross-endpoint atomic consistency, or that the account ID identifies DEMO versus live.

### Additional official sources rechecked 2026-12-29

- Stop-order placement (trigger, 408 response, non-idempotency): https://docs.trading212.com/api/orders/placestoporder_1.md
- Cancellation (acceptance, race caveat, 408 response): https://docs.trading212.com/api/orders/cancelorder.md
- Account summary (field semantics): https://docs.trading212.com/api/accounts/getaccountsummary.md

## Gates still unresolved (docs are not operational proof)

1. **Credential/account provenance:** establish without exposing secrets that any future key is specifically DEMO and read-only for research; independently verify returned account ID/environment before accepting data. Help Centre warns real/demo key versions may differ; docs do not show a public, unauthenticated account-environment identity check.
2. **Instrument identity:** persist and validate ticker + ISIN + currency/type against current DEMO metadata and intended account; confirm ticker stability/contract identity and reject ambiguous or stale mappings.
3. **History reconciliation:** in authorized read-only DEMO testing, verify paging termination, observed ordering, all fill records, partial fills, cancellations/replacements, duplicate/revised records and time semantics; reconcile order IDs and aggregate fill quantities against order requested/filled quantities and independent platform evidence. Docs specify cursor pagination and fields, but not sort order or a completeness/reconciliation guarantee.
4. **Protective controls:** do not count a separate stop POST as atomic protection for an entry. Before any execution-oriented testing, require explicit evidence of bracket/contingent semantics or a fail-closed tested workflow for the entry-to-stop gap, non-idempotent timeouts/retries, stop rejection/cancel/replace, and unprotected position handling. The cancel endpoint warns cancellation can lose a race with a fill; after a cancellation request, reconcile the order state rather than treating request acceptance as proof of cancellation. A stop trigger does not guarantee execution price.

## Official sources reviewed (live extracts on observation date)

- API overview (environments, scope, auth, rate limits, pagination): https://docs.trading212.com/api
- Stop order: https://docs.trading212.com/api/orders/placestoporder_1.md
- Stop-limit order: https://docs.trading212.com/api/orders/placestoporder.md
- Market order: https://docs.trading212.com/api/orders/placemarketorder.md
- Limit order: https://docs.trading212.com/api/orders/placelimitorder.md
- Active/pending orders: https://docs.trading212.com/api/orders/orders.md
- Cancel order: https://docs.trading212.com/api/orders/cancelorder.md
- Historical orders and fill schema: https://docs.trading212.com/api/historical-events/orders_1.md
- Account summary: https://docs.trading212.com/api/accounts/getaccountsummary.md
- Instrument metadata: https://docs.trading212.com/api/instruments/instruments.md
- Official Help Centre key guidance: https://helpcentre.trading212.com/hc/en-us/articles/14584770928157-Trading-212-API-key

**Limitations:** this is documentation review, not an authenticated DEMO validation. Official reference is marked beta and under active development. Search/reference coverage cannot prove absence of undocumented, product-only, or newly added capabilities; claims above are scoped to pages reviewed. A legacy historical-items URL surfaced in search but returned 404 on live fetch and was not relied on; the canonical historical-events endpoint above was fetched live.
