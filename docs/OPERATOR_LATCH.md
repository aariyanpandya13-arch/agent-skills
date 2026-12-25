# Supplemental operator stop latch (offline-only)

## What this adds

`operator_latch.py` provides a small local, persistent **veto signal** for processes that deliberately consult it:

- `OperatorLatch(path).latch(reason)` appends a timestamped event and durably sets a sticky stop marker.
- Writes are serialized across cooperating POSIX processes with `flock`, then committed by fsync + atomic replace. The state directory and files are private (`0700`/`0600`); symlinks, unsafe permissions, malformed state, and lock/read/write failures are rejected. `must_stop()` treats failures as a stop.
- There is intentionally no clear/reset/unlock/authorization method. A later operator-controlled recovery process would need its own reviewed procedure; no recovery policy is assumed here. This is not tamper-proof: a process running as the same OS user can remove or rewrite local files, so that user/process boundary is not a secure witness.

## Strict boundary

This code is **not connected to `bot.py`, the existing `safety_state.py`, a scheduler, or the separate order-capable plugin**. Nothing in this change intercepts broker traffic, cancels a live process, revokes credentials, or stops a non-cooperating tool. It is not a production kill switch and it does not prove an independent runtime boundary.

A missing latch only means that this particular veto marker has not been written. It is **not** a green light, account verification, user approval, policy decision, or authorization to prepare or submit an order. Any future consumer must evaluate this veto as one input alongside separately approved account, risk, reconciliation, runtime-isolation, and human-supervision gates; on an error it must stop. It must also address the check-to-action race, which this file lock cannot eliminate for a process that releases the lock before acting.

No account data, secrets, credentials, network calls, or orders are used. This change does not alter demo/live settings or grant any capability. Do not infer readiness from its tests.

## Offline verification

Run `python -m unittest tests.test_operator_latch`. Tests cover sticky behavior, concurrent process writers, private permissions, corrupt state, symlink rejection, and fail-closed status. The concurrency guarantee is limited to processes using this same local latch and cooperating on the lock protocol.
