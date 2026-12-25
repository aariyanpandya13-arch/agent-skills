# Supplemental operator stop latch (offline-only)

## What this adds

`operator_latch.py` provides a small local, persistent **veto signal** for processes that deliberately consult it:

- `OperatorLatch(path).latch(reason)` appends a timestamped event and durably sets a sticky stop marker.
- Writes are serialized across cooperating POSIX processes with `flock`, then committed by fsync + atomic replace. The state directory and files are private (`0700`/`0600`); symlinks, unsafe permissions, malformed state, and lock/read/write failures are rejected. `must_stop()` treats failures as a stop.
- There is intentionally no clear/reset/unlock/authorization method. A later operator-controlled recovery process would need its own reviewed procedure; no recovery policy is assumed here. This is not tamper-proof: a process running as the same OS user can remove or rewrite local files, so that user/process boundary is not a secure witness.

## Connection to the offline bot preflight

`bot.py` now consults `OperatorLatch(safety_state.directory).must_stop()` during its local preflight, before either offline output or its permanently blocked non-dry-run path. A latched signal, or an unreadable/unsafe latch state, stops that invocation. The latch shares the `T212_STATE_DIR` selected for `safety_state.py` (or its existing default state directory).

This connection is deliberately only an additional local veto: the bot still performs no broker calls, does not read credentials, does not prepare or submit orders, and does not gain any trading capability. A missing latch means only that the marker has not been written; it is **not** a green light, account verification, user approval, policy decision, or authorization. This is not an order gate for another process, does not intercept broker traffic, cancel a live process, revoke credentials, or stop non-cooperating tools. The latch lock also does not eliminate a check-to-action race for a hypothetical consumer that releases it before acting. It is not a production kill switch or proof of independent runtime isolation.

No account data, secrets, credentials, network calls, or orders are used. This change does not alter demo/live settings or grant any capability. Do not infer readiness from its tests.

## Offline verification

Run `python -m unittest tests.test_operator_latch`. Tests cover sticky behavior, concurrent process writers, private permissions, corrupt state, symlink rejection, and fail-closed status. The concurrency guarantee is limited to processes using this same local latch and cooperating on the lock protocol.
