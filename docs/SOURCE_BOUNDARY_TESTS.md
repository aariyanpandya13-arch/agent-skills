# Standalone bot source-boundary tripwires

The `tests/test_source_boundary.py` checks a narrow, reviewable property of the current `bot.py` source:

- its imports remain exactly the reviewed allowlist, including aliases and duplicate/grouped import nodes (any import change requires review/update);
- it makes no direct calls on the injected `session` adapter; and
- it has no direct AST calls using common write/raw-transport method names (`post`, `put`, `patch`, `delete`, `request`, `send`, `urlopen`, `urlretrieve`).

The current standalone draft has no broker transport imports or calls. It needs no broker credentials and does not read `T212_API_KEY` or `T212_API_SECRET`; tests pass malicious mappings that raise if either name is accessed. Run with `python -m unittest discover -s tests -v`. The non-dry-run behavior is also exercised independently of these AST checks by `tests/test_bot_run_safety.py::TestBlockedRun::test_non_dry_run_is_blocked_and_persists_manual_halt`: it invokes `bot.run` with `T212_DRY_RUN=false` and a forbidden fake adapter, then checks the blocked return, persisted manual halt, and lack of adapter access. The source checks use Python's AST, not text/regex matching, so ordinary formatting and comments do not affect them.

## Important limit

This is a source-review tripwire, **not a security guarantee or deployment containment**. It only checks `bot.py`'s parsed syntax against a finite list of direct call/import shapes. Aliasing, dynamic imports/code, indirect libraries, child processes, other files, installed artifacts, secrets, agent tools, proxies, remote helpers, network reachability, broker scopes, and deployed runtime configuration are not established by these tests. They do not constrain the separate order-capable skill/plugin, which can bypass the standalone bot entirely. Passing tests must not be cited as proof that the plugin or account cannot write.

For actual plugin containment, verify the deployed worker boundary outside this repository: remove trading credentials or prove broker-side read-only scopes, and enforce default-deny egress for the worker and its children (including alternate routes and remote helpers). Keep manual Trading 212 app/demo activity separate and available; this source-only change does not alter it, runtime settings, or services. Do not enable orders based on these tests.
