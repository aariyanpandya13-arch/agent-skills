# Trading 212 order protection evidence

**Observed 2026-12-24 (Europe/London), via live public official pages.** Research only: no broker/authenticated API calls, credentials, order placement, or support contact. This is a documentation finding, not operational proof.

## Finding

**Atomic parent-entry + broker-side attached stop / OCO bracket is not established for the documented Trading 212 Public API.** The current public API reference (v0, marked beta) says it is enabled only for Invest and Stocks ISA. Its Orders section describes these separate order-creation operations:

- `POST /api/v0/equity/orders/market` — market order; request `ticker`, signed `quantity`, optional `extendedHours`.
- `POST /api/v0/equity/orders/limit` — limit order; `ticker`, `quantity`, `limitPrice`, `timeValidity`.
- `POST /api/v0/equity/orders/stop` — stop order; `ticker`, `quantity`, `stopPrice`, `timeValidity`.
- `POST /api/v0/equity/orders/stop_limit` — stop-limit order; stop and limit prices, quantity, ticker and validity.

The endpoint reference describes each as creating a single order and exposes no documented parent/child, attached-exit, OCO/group, contingency, or atomic multi-leg request in these operations. The reference's active-order schema has one order `id`, type, side, quantity, prices and status. This means a sequence of entry POST then stop POST is **not documented as atomic or attached**. It creates an entry-to-protection gap unless broker evidence proves otherwise. The reviewed public reference does not establish that an undocumented/newer API feature cannot exist; do not convert this gap in evidence into a universal claim of nonexistence.

API stop orders trigger a market order, not a guaranteed-price exit. Official support explicitly warns that volatility/gaps can make execution differ from the stop level and losses larger than expected. Stop-loss is not a guaranteed maximum-loss bound. The API docs also mark order-placement calls non-idempotent (repeating may duplicate orders); do not blindly retry an uncertain request. Cancel docs say cancellation is not guaranteed once filling is underway.

## UI capability is account-type specific

- **Invest/Stocks ISA:** Official “Stop Orders” describes an ordinary sell-stop workflow on an instrument: choose Sell, choose Stop, set price, set shares and review/confirm. Official Invest order-screen guidance documents Market/Limit/Stop/Stop-Limit price selection. These pages do not document a linked entry-plus-stop/OCO bracket for Invest/ISA. A human may be able to place a separate sell stop after an entry is filled, but that is sequential, leaves an exposure gap, and is not evidence of an attached bracket.
- **CFD UI:** Official CFD support says TP and SL can be set “before opening a position” as part of trade setup; it also says standard pending CFD limit/stop entry orders can have attached TP and SL. These are platform/UI capabilities documented for **CFD**, not the Public API (which the API overview says is only Invest/Stocks ISA), and do not establish an equivalent Invest/ISA UI or API feature. For CFD pending orders, support says if the first tradable price is already beyond attached TP/SL, the entire entry+exits is cancelled. CFD SL execution can still differ from stop level during gaps/volatility.

Accordingly, **a user can manually configure an entry with attached TP/SL in the CFD UI according to official support**, after selecting the correct CFD account and reviewing the ticket; this report did not interact with the UI or submit any order. Do not describe this as available for the bot's Invest/ISA API route, or as guaranteed loss protection. A demo-only UI rehearsal is the least-risk way to validate the actual ticket for the intended account; do not move to live or treat a screenshot/ticket option as broker-confirmed execution semantics.

## Safe disposition / mitigation

Keep autonomous entry writes fail-closed. Do not replace atomic protection with “entry then stop”, a local watcher, a retry, or a stop-price-as-loss-cap assumption. For route-safe work, keep broker transport mocked/offline and assert every create/cancel path is denied; optionally rehearse UI discovery manually in a Demo account without live credentials. Public API documentation lists a paper-trading host (`https://demo.trading212.com/api/v0`), but this review did not call it and did not verify account/runtime routing. No order action was taken.

## Evidence and limits

Official live pages reviewed:

- API overview (beta; Invest/Stocks ISA scope; environments): https://docs.trading212.com/api
- API Orders index/operation inventory: https://docs.trading212.com/api/orders
- Market: https://docs.trading212.com/api/orders/placemarketorder
- Limit: https://docs.trading212.com/api/orders/placelimitorder
- Stop: https://docs.trading212.com/api/orders/placestoporder_1
- Stop-limit: https://docs.trading212.com/api/orders/placestoporder
- Active order schema: https://docs.trading212.com/api/orders/orders
- Cancel semantics: https://docs.trading212.com/api/orders/cancelorder
- Invest/ISA stop-order UI steps and market behavior: https://helpcentre.trading212.com/hc/en-us/articles/360007081277-Stop-Orders
- Invest order screen: https://helpcentre.trading212.com/hc/en-us/articles/39211011634077-The-Invest-order-screen-has-a-new-look
- CFD TP/SL behavior and gap warning: https://helpcentre.trading212.com/hc/en-us/articles/360007435978-Take-Profit-and-Stop-Loss-Orders
- CFD pending entries with attached TP/SL: https://helpcentre.trading212.com/hc/en-us/articles/360007435878-What-are-the-CFD-Pending-Orders
- CFD TP/SL before opening/modifying: https://helpcentre.trading212.com/hc/en-us/articles/360007435998-Can-I-set-both-profit-and-loss-values-for-the-Take-Profit-Stop-Loss-Order-on-my-open-position

These were read live on 2026-12-24. The API overview identifies the reference as beta/actively developed. Search and listed endpoint inventory are evidence of what the reviewed public pages document—not proof that no private, product-only, later, or undocumented feature exists.

## Evidence still needed before reconsidering the gate

1. Broker-issued, current documentation or written public support answer for the exact target account/product and API: whether a **single request** accepts entry plus attached stop (and TP/OCO if required), whether protection is broker-held and active before/at each partial fill, and how quantities adjust through partial fills, rejects, cancels, replaces, corporate actions and reconnects.
2. Contractual/operational semantics for stop trigger, order type, market gaps, hours, expiry, rejection, fill/cancel races, and whether exits are mutually cancelling OCO. A stop price alone cannot establish a maximum loss.
3. If the intended path is UI-only: verify the exact intended **Invest/ISA** UI offers a linked bracket and document its semantics; CFD support pages are not sufficient. Do not ask Toqi to execute a live test.
4. Only after authoritative evidence, independently review a no-live test plan and fail-closed handling of unknown acceptance, unprotected/partial positions, duplicate writes and reconciliation. Until then, no autonomous dependent entry orders.
