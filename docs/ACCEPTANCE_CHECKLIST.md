# Trading bot staged acceptance checklist

**Source review status:** I independently verified the source-specific descriptions in this checklist against the local archive exported from `/tmp/agent-skills-audit` `FETCH_HEAD` commit `bf5a8563532da8d8651caef2ae04765821b3e31e`. This is static review of that source snapshot only—not verification of the deployed runtime, active account state, plugin installation, broker permissions, or network controls. No acceptance gate is passed by this source review.

**Current disposition: OFFLINE / NON-TRADING ONLY.** This checklist is an acceptance plan, not approval, evidence of deployment, or a claim that any gate has passed. No broker connection, credentials, orders, publishing, or changes to the existing safety documents were made for this checklist.

## Evidence and status rules

- **PASS** only when the named artifact/evidence is attached, independently reviewable, and tied to the exact source revision, build, configuration, and test run.
- **OPEN** = not demonstrated. **USER DECISION REQUIRED** = no test can close the gate until Aariyan decides. **BLOCKED** = a known unresolved limitation. **DOC/CODE ONLY** = source text or local implementation exists, but not verified as an effective runtime control.
- Evidence must distinguish source behavior, test-harness behavior, and actual deployed host/account behavior. A test passing in a harness does not attest deployment.

**Reviewed baseline:** audit tree `origin/review/demo-safety-research-20261222`, `FETCH_HEAD` commit `bf5a8563532da8d8651caef2ae04765821b3e31e`; the source identity is verified for this static review. Earlier progress reported 105 passing tests, but tests were not rerun for this review and no test result is newly claimed here. No API access or current broker state was used; the deployed runtime remains unknown, and no runtime, account, network, stop, or broker-state acceptance is claimed.

## Decisions required before any connected trial

Record each decision in a dated, versioned approval record. No inferred defaults count as user approval.

1. **Existing holdings and orders — USER DECISION REQUIRED.** Conservative interim rule: count all existing demo holdings against the £500 budget, adopt none as bot-owned, and block new entries while any holding, active/pending/unknown order, or unreconciled manual activity exists. Aariyan must explicitly confirm this default or specify a different treatment; no unrelated holding may be silently liquidated or treated as bot capital.
2. **Equity definition and currency — USER DECISION REQUIRED.** Choose the precise equity denominator and authoritative source, base currency, treatment of cash/reserved funds/investments, realized and unrealized P&L, fees, FX, and manual activity. Do not treat Trading 212 `totalValue` as cash-inclusive equity: the mapping says it is investments value. Document how it reconciles with the £500 demo budget.
3. **Markets and data — USER DECISION REQUIRED.** Specify allowed instruments/exchanges, quote/bar source and entitlement, timeframe, benchmark source, currency/FX policy, session/calendar and corporate-action handling, and freshness/quality requirements. Until selected and validated, no market-data input is authorized.
4. **Benchmark and acceptance thresholds — USER DECISION REQUIRED.** Select benchmark(s), evaluation dates/data split, and numeric pass/fail criteria (including holdout return/excess return, drawdown/loss, costs and minimum sample/trades). Current code reports holdout vs benchmark but no approved pass threshold exists. Synthetic results cannot establish performance.
5. **Research trial cap — USER DECISION REQUIRED.** Confirm a total lifetime limit and whether it covers candidate attempts across runs, datasets, users, and ledger paths. Code assumes 20 lifetime trials per local SQLite ledger, but the ledger is deletable and an alternate path creates another budget; that is not a global cap. Until an enforceable scope and cap are chosen and tested, do not use holdout results for selection or claim a bounded experiment.
6. **Demo execution scope/cap — USER DECISION REQUIRED.** If ever considered, explicitly choose the trial window, maximum order count, notional/exposure and loss limits, permitted actions, operator/supervision, and stop conditions. These must be separate from research trial count and the £500 budget. No amount or duration is approved now.
7. **Execution approval — USER DECISION REQUIRED.** Any future order-writing stage requires a separate, explicit approval after prior gates pass, naming the exact demo account/environment, build/config, allowed operations, caps, and time window. Approval is stage-specific, revocable, and never grants live trading permission. No current execution approval exists.

## Staged gates

### Stage 0 — Freeze and resolve scope (required before further work beyond offline tests)

- [ ] **PASS only with:** all seven decisions above recorded; exact demo account identity/environment and account ownership independently confirmed; baseline state captured and manually reconciled; approver and reset authority named.
- **Evidence:** signed/dated decision record, account/environment proof, timestamped baseline reconciliation, and explicit stage authorization.
- **Status: USER DECISION REQUIRED / OPEN (account baseline and outstanding operating details).** The £500 demo budget is confirmed; the existing policy targets—one position, 0.5% planned risk per trade, daily halt at 2% loss or 3 consecutive losses, and 10% peak-drawdown halt—are requirements to preserve and validate, not new user decisions. These targets are not proof of effective safeguards or loss guarantees. Current account state, existing holdings/orders, equity/loss denominator details, and reset authority remain unverified or open as appropriate.

### Stage 1 — Offline-only source, research, and risk acceptance

- [ ] Review every executable write path and caller (create, cancel/delete, modify/replace, stop, retries, startup/recovery, scheduled jobs, CLI, plugins); trace every environment/default resolution. Missing, malformed, conflicting or unset mode must fail closed, never select live. Prove autonomous live paths are unreachable in the tested build.
- [ ] With no network route, real credentials, or broker, test deny-by-default for every write path and retry/recovery branch; test unset/invalid/conflicting configuration; assert the bot cannot write. Include child processes, DNS, IPv4/IPv6, redirects, proxy variables and secret mounts in boundary tests. Preserve commands, outputs, source/build hashes and environment.
- [ ] Test risk arithmetic and fail-closed inputs: stale/future quote and account snapshots, clock drift, snapshot skew, UTC-day mismatch, incomplete holdings/account scope, unknown/mismatched broker state, daily-loss and consecutive-loss thresholds, peak drawdown latch/manual reset, invalid decimals/prices, quantity rounding, and budget/risk invariants. Test exact boundary values and one-unit-over/under cases.
- [ ] Establish that a **planned stop risk** calculation (`quantity × (entry − stop)`) is only a sizing estimate. Test and document that gap-through-stop execution can realize a larger loss; no loss ceiling or guaranteed stop price may be claimed. Planned 0.5% risk and 2%/10% halt thresholds do not limit realized losses.
- [ ] Research validation must test aligned, chronological OHLC bars, missing/stale gaps, benchmark alignment, no look-ahead (signal on preceding completed close, next-bar-open execution), deterministic candidate selection, chronological train/holdout split, and that holdout is not retuned. Record full trial-ledger behavior and demonstrate why separate/deleted SQLite files bypass the assumed cap until a global cap exists.
- [ ] Report synthetic fixtures strictly as software checks. The prototype uses long-only momentum candidates (default lookbacks 20/40/60/90/120 days; stop fractions 3/5/8/10%), selects on training returns, then evaluates once on holdout against a benchmark. Its OHLC stop model assumes stop-price fills when touched and open fills on gaps; it omits fees, spread, FX, taxes, corporate actions, liquidity, survivorship and realistic execution. Inputs are assumed GBP-compatible. These results are not a live signal, realistic backtest, edge claim, broker stop, or performance evidence. Require the user-selected markets/data, trial cap, benchmark, and thresholds before interpreting research output.
- [ ] Independently rerun the complete offline test suite on the reviewed commit and report exact command, environment, test count/result, artifacts, and failures. Do not substitute the supplied self-reported 105-test count.
- **Evidence:** immutable test logs/artifacts, source/build hashes, reviewed write-path inventory, fixture definitions, risk boundary results, research inputs/results/caveats, and independent reviewer sign-off.
- **Status: DOC/CODE ONLY / OPEN.** The draft contains offline risk/research implementations and test files; no test run or independent review is asserted by this checklist. Risk module README says it is not connected to the bot and is not a trading safeguard.


Continued in [stages 2–4](ACCEPTANCE_CHECKLIST_PART2.md).
