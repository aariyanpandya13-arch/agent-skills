# Trading 212 demo bot: safety gates

**Status: not approved for autonomous orders.** Audit found order `POST`/`DELETE` paths and unset environment defaults that can select live mode; deployed host/runtime is unknown. A draft or policy cannot independently block the plugin or restrict an account. This threat model is not evidence controls are deployed. No executable orders or real credentials during checks.

## Scope and threats

- Bot is intended for demo only. The user's Trading 212 app is separate: this document neither disables nor monitors manual trading there. Manual demo use may continue, but bot writes stay off; reconcile manual activity before later automation.
- Intended policy: £500 demo budget, one position, 0.5% of equity planned risk/trade, daily halt at 2% loss **or** 3 consecutive losses with UTC reset, 10% hard halt with manual reset. These are targets, not verified limits or loss guarantees. Stops can gap; losses may exceed planned risk and thresholds.
- Threats: live/demo confusion, leaked/overprivileged keys, alternate write paths, duplicate writes, uncertain outcomes, stale/inconsistent data, crashes, ledger rollback, bad clock/calendar/data, and stops not placed/filled.

## Write paths and runtime boundary

Inventory every write route/caller: create (`POST`), cancel/delete (`DELETE`), modify/replace, stop/contingent orders, retries, scheduled jobs, startup recovery, CLI and plugin alternatives. Trace environment/default resolution. Missing, malformed or conflicting settings must fail startup; unset must never mean live. Any reachable autonomous live path fails review. These are requirements, not proof the plugin/account is blocked.

For a future connected demo runtime, use a separately controlled host/container, default-deny egress and the narrowest required demo API destination allowlist. Reject redirects and unapproved hosts, ports, protocols, proxies, DNS and IPv4/IPv6 routes. Separate demo credentials; never mount, inherit or fall back to live secrets. Use a genuinely read-only credential if provider-supported; verify this rather than assume it. If unavailable, use no credentials offline and do not equate network filtering with account-level read-only access.

**Offline tests:** isolated harness, fake credentials, mock broker, no internet route/real keys. Exercise every inventoried write path, retry, recovery and environment combination; assert writes denied and live/unset configuration fails closed. Test process egress (children, redirects, DNS, address families) and secret mounts/permissions. Record build/config and results. This proves only harness behavior, not enforcement by the unknown deployed host, real API behavior, or that another client cannot write the account. Before a connected run, independently attest actual runtime, routes, secrets and demo identity. No live probes or test orders.

## Blockers: stops, ledger, reconciliation

- **Atomic protective stop is unproven and blocks dependent entries.** No evidence entry plus stop is atomic, stop accepted/attached before exposure, or correct through partial fills/changes. A local watcher, separate stop request, alert or risk calculation is no substitute guarantee. Even a confirmed stop may gap or fail to fill at stop price. Do not automate dependent entries until exact broker behavior is established from authoritative evidence and independently reviewed.
- Keep an append-only durable ledger of intents, request IDs/payload hashes, responses, fills, cancels, stop state, snapshots and reconciliation decisions. A local DB/file alone is not rollback-proof. Require a separately administered durable external witness, independently obtained and authenticated, with monotonic rollback protection; a signature alone is not sufficient. Define retention/recovery and halt writes if evidence is missing, stale or disagrees. The offline comparison prototype has no witness service, authentication, freshness, storage or append protocol. No tamper-proof claim without a tested witness and rollback/restore drill.
- Test crash windows: before intent persistence; after persistence/before send; after send/before reply; after broker acceptance/fill but before local record; after ack/before stop or witness checkpoint; during cancel/replace/restart. Persist intent before dispatch. Timeout, crash, malformed reply or uncertain acceptance => **unknown**, halt writes and reconcile; never retry automatically or infer failure from no ack. Trading 212 documents the stop endpoint as non-idempotent: repeating a request can create duplicates. Idempotency assumptions do not remove this gate.
- Reconcile documented current open positions and active orders, and paginate documented historical orders and associated fill data from a known boundary. Map every required field to authoritative API documentation; do not assume separate cancellation, historical balance or position-snapshot endpoints exist. Missing data needed for reconciliation remains a blocker. Detect missing/duplicate pages, loops, gaps, stale cursors and inconsistent totals; incomplete history fails closed. Broker reads may be non-atomic: separate snapshots are not one coherent instant. Record timestamps/cursors; repeat to a defined stable criterion. No writes while state is mixed or ambiguous.

## Clock, calendar, data

Pin timezone; use synchronized UTC and monotonic-clock health checks. Unknown/drifting/backwards time hard-halts. Define sessions, holidays, DST and freshness limits; the agreed daily-loss reset is UTC. Use versioned validated calendar/data with timestamps. Unknown session/holiday, stale/missing/out-of-order quote, invalid size/price or feed disagreement => no new order. No guess, silent fallback or machine-local date as authority. These gates do not prevent gaps/losses.

## Decisions needed from Aariyan

Confirm: (1) exact demo account/environment identity and proof; (2) baseline equity/currency and how it relates to the settled £500 total demo budget; (3) treatment of existing holdings/orders; (4) loss denominator, fees and unrealized P&L; (5) how the bot pauses and reconciles if manual demo trades occur; (6) who may authorize 10% hard-halt reset. Approval is for next specified stage only, not blanket live trading.

## Workflow and independent gates

1. **Freeze:** bot writes off; preserve draft/audit notes. No keys/orders.
2. **Resolve:** record six decisions, account and budget; reconcile current state/holdings.
3. **Offline review:** inventory/defaults; mock-denial, crash/retry, pagination/reconciliation, witness rollback/restore, clock/calendar/data and risk/halt tests. No broker connection.
4. **Independent audit:** reviewer other than implementer checks source/build, all writes/defaults, test evidence, ledger/recovery and threat coverage. Separately attest actual runtime boundary, credential separation and demo identity before connection. Missing evidence, discrepancy or uncertainty fails.
5. **Demo authorization:** after its own preconditions and approval, read-only reconciliation may begin even while write blockers remain. No writes until all write-specific gates close and a separate explicit, supervised stage approval is given. Uncertainty halts; demo approval never grants live permission.

**Release rule:** remain non-trading until stop evidence, actual-runtime boundary, external-ledger rollback detection, complete reconciliation, user decisions and independent gates pass. This does not block manual app use or claim to restrict the account.
