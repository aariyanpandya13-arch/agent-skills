# Acceptance checklist: stages 2–4

Continued from [stages 0–1](ACCEPTANCE_CHECKLIST.md).

### Stage 2 — Reconciliation and rollback safety (offline/mock first; blocks any writes)

- [ ] Map each required broker field to authoritative documentation and preserve raw responses, retrieval time, pagination cursor/path, and source version. Mapping proposes account summary, active orders, historical orders/fills, and current positions. Missing/invalid values are unknown, never zero.
- [ ] Prove complete pagination to documented terminal evidence; fail closed on malformed/out-of-host `nextPagePath`, repeated cursor/path, missing pages, loops, gaps, stale cursors or inconsistent totals. Do not assume sort order, lookback/retention, stable fill↔order joins, cancellation history, historical balances or positions; documented mapping identifies these as unresolved. If required state cannot be proven complete, stop.
- [ ] Reconcile open positions, active orders, paginated history/fills, external/manual activity, and local ledger under non-atomic broker snapshots. Record timestamps/cursors; repeat until a pre-agreed stable criterion passes; no writes while state is mixed, stale, incomplete, or ambiguous. `initiatedFrom` is not proof of bot ownership; treat unknown/external activity as manual and reconcile it.
- [ ] Use an append-only durable ledger for intents, request IDs/payload hashes, responses, fills, cancels, stop state, snapshots and decisions. Demonstrate an independently administered external witness with authenticated independent acquisition, freshness, monotonic rollback protection, retention and recovery. A local file/SQLite ledger or signature alone is insufficient.
- [ ] Run rollback/restore and crash-window drills: before intent persistence; after persistence/before send; after send/before reply; after broker acceptance/fill/before local record; after ack/before stop/witness checkpoint; during cancel/replace/restart. Persist intent before dispatch. Timeout, crash, malformed reply or uncertain acceptance means **unknown**: halt writes, reconcile, and never auto-retry or infer failure from no acknowledgement. Verify duplicate-write prevention without assuming idempotency.
- **Evidence:** authoritative field mapping, complete mock pagination/error suite, reconciliation snapshots and stable-state proof, witness design/independent verification, rollback drill artifacts, and reviewer sign-off.
- **Status: BLOCKED / OPEN.** No API access or current broker state. The documentation says stop endpoint retries are non-idempotent; no historical completeness policy, witness service, or deployed rollback protection is established.

### Stage 3 — Actual runtime and network boundary (demo read-only only, after Stages 0–2 prerequisites)

- [ ] Before connection, independently attest the exact deployed host/container, image/build, configuration, process tree, account identity, secret mounts/permissions, and all alternate clients/plugins. The checked-out policy or source is not proof these controls are deployed.
- [ ] Demonstrate a separately controlled runtime with default-deny egress and only explicitly approved demo API destination(s); reject redirects and unapproved hosts, ports, protocols, proxies, DNS and IPv4/IPv6 routes. No live credentials mounted, inherited, or fallback-resolvable. Verify provider-supported read-only credential properties rather than assuming them. If no independently verified read-only credential exists, do not connect.
- [ ] Keep order writes disabled at every layer, including plugin routes, scheduled jobs, retries, startup recovery and manual command paths. The Trading212 order-capable plugin is a separate potential bypass and must be independently disabled/removed or effectively blocked and attested.
- [ ] Test actual runtime egress and secret isolation using harmless read-only checks only, then independently verify effective controls. No probes or orders against live endpoints; no test orders against demo.
- **Evidence:** signed runtime/network/account attestation, exact artifact/config hashes, allowlist and deny-test results, secret inventory without exposing secret values, plugin/write-path disposition, and independent reviewer sign-off.
- **Status: BLOCKED.** Deployed runtime/host and current account state are unknown. Source documentation explicitly warns that policy cannot itself block a plugin or restrict an account. No actual network boundary is demonstrated.

### Stage 4 — Explicit supervised demo write trial (not authorized; stop gate unresolved)

- [ ] Requires Stages 0–3 PASS plus authoritative evidence and independent review that entry/stop semantics, ledger witness, reconciliation completeness, write-path inventory, actual runtime boundary and all user decisions are closed.
- [ ] **External protective stop is unverified.** The mapped stop endpoint is separate from entry, non-atomic, non-idempotent, and may execute as a market order with slippage. A local watcher, separate stop request, alert, simulator, or sizing calculation is not equivalent to atomic broker protection. No dependent entry or autonomous order is accepted until exact behavior is established from authoritative evidence and independently reviewed; if the stop gap cannot be eliminated or explicitly accepted with approved residual risk, remain no-write.
- [ ] Only after all prerequisites, obtain the separate scope-limited execution approval from decision 7. Run supervised demo-only operations within the decision-6 caps; stop on any mismatch, stale/incomplete state, unknown outcome, stop/witness failure, unexpected external activity, or breached threshold. Record every intent/result and reconcile before continuing.
- **Evidence:** all prior evidence plus exact approval, supervised run log, broker-state reconciliation, stop behavior evidence, and post-run rollback/witness verification.
- **Status: BLOCKED / NOT AUTHORIZED.** No order execution is approved.

## Global invariants and release rule

- **Manual Trading212 app use is unaffected.** This bot checklist neither disables nor monitors manual activity. Any manual demo action must be reconciled before a later bot trial; it is not bot-test evidence.
- **No live trading.** Demo-only approval, if ever granted, cannot authorize live credentials, hosts, or orders.
- **No deployment claim from source/tests.** Keep separate statements for documented code, locally tested behavior, and independently attested deployed behavior.
- **Release rule:** remain offline and non-trading until every applicable stage gate is PASS with evidence and separate authorization. Any missing evidence, ambiguity, incomplete broker state, or failed independent review keeps the gate closed. A policy document is not a control, and a planned stop is not a guaranteed maximum loss.
