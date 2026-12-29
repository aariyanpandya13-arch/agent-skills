# Standalone bot setup and limitations

This document covers only `bot.py`, the small AAPL example in this repository. The standalone program is **offline-only**: it has no broker transport, makes no API reads or writes, and has no order-submission path. It does not discover or reconcile account holdings or open orders. **It requires no API key, API secret, or other broker credentials, and does not read credential environment variables.** This is not proof of plugin containment, network isolation of other processes, or an account-wide safety policy.

## Current behavior

- `T212_ENV` must be explicitly set to `demo`; missing, blank, malformed, or any other value is rejected before local safety-state access. This standalone program accepts no live mode and makes no broker connections. Do not set up or provide broker credentials for it; it does not read them.
- `T212_DRY_RUN` defaults to `true`. In this mode it prints an explicit offline-stop message and says broker holdings/orders were not reconciled. It prepares no order.
- If `T212_DRY_RUN=false`, execution is still disabled. The program writes a local `blocked_before_submission` intent with quantity `0`, latches a halt, prints a stop message, and exits nonzero. It does not inspect holdings or orders first. There is no automatic retry or broker access in either mode.
- The advisory halt/intent file defaults to `~/.local/state/trading212-bot/state.json`; `T212_STATE_DIR` can point elsewhere. Directory/file permissions are restricted and writes are atomic. Missing state means no halt; corrupt, malformed, symlinked, wrongly owned, or overly permissive state stops execution.
- This state is local and advisory, not durable or shared. It can be bypassed by changing `T212_STATE_DIR` or deleting/replacing the file; missing state explicitly means no halt. There is no tamper-proofing, shared lock, or guarantee that a halt survives. Do not rely on it as an enforcement boundary.
- GitHub Actions runs only on manual `workflow_dispatch` and executes offline unit tests; it has no credentials, does not run `bot.py`, and makes no broker requests.

## Local offline run

No API key, secret, `requests` dependency, or network setup is needed. Explicitly choose the only accepted mode (`demo`) each time; omitting it is a safe-stop error. The bot remains offline-only and setting demo does not authorize broker access or orders.

```bash
T212_ENV=demo python bot.py
```

To test the blocked non-dry-run path, still explicitly set demo and use a temporary state directory so the halt does not affect your normal local state:

```bash
T212_ENV=demo T212_STATE_DIR="$(mktemp -d)" T212_DRY_RUN=false python bot.py
```

Run the offline unit tests with:

```bash
python -m unittest discover -s tests -v
```

The run tests inject a forbidden broker adapter and assert it is not accessed; AST tripwires check the current import/transport surface. The suite does not contact Trading 212 or place trades. These tests are source/test evidence only, not a security boundary against indirect or external network paths.

## What is not established

The offline bot does not read actual broker positions or orders, so it cannot determine whether the target is met, whether any other holding exists, or whether open/pending/unknown orders or manual activity are present. The account-wide policy remains unconfirmed and is not implemented as an operational gate. No witness or external broker guarantee has been demonstrated. The separate order-capable plugin and deployed runtime/network controls remain outside this program; do not infer containment or readiness for autonomous demo/live trading from this bot or its tests.
